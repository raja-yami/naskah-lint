"""Tes HttpGateway/HttpPolicy: backoff, Retry-After, throttle, anggaran, circuit breaker."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from naskah_lint import net


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _gateway(policy: net.HttpPolicy | None = None, **kwargs):
    sleeps: list[float] = []
    gateway = net.HttpGateway(policy, sleep=sleeps.append, **kwargs)
    return gateway, sleeps


def test_success_returns_json() -> None:
    gateway, sleeps = _gateway()
    client = _client(lambda r: httpx.Response(200, json={"ok": 1}))
    assert gateway.get_json(client, "https://x/a", {}, "S") == {"ok": 1}
    assert gateway.requests == 1 and gateway.errors == 0 and sleeps == []


def test_404_returns_none_and_other_errors_fail() -> None:
    gateway, _ = _gateway()
    assert gateway.get_json(_client(lambda r: httpx.Response(404)), "https://x", {}, "S") is None
    assert (
        gateway.get_json(_client(lambda r: httpx.Response(500)), "https://x", {}, "S") is net.FAILED
    )
    assert gateway.errors == 1


def test_invalid_json_and_network_error_fail() -> None:
    gateway, _ = _gateway()
    assert (
        gateway.get_json(_client(lambda r: httpx.Response(200, text="x")), "https://x", {}, "S")
        is net.FAILED
    )

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("t", request=request)

    assert gateway.get_json(_client(boom), "https://x", {}, "S") is net.FAILED
    assert gateway.errors == 2


def test_429_then_success_uses_retry_after_and_counts_attempts() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(200, json={"v": 1})

    gateway, sleeps = _gateway()
    assert gateway.get_json(_client(handler), "https://x", {}, "S") == {"v": 1}
    assert sleeps == [3.0]
    assert gateway.requests == 2


def test_exponential_fallback_clamped_and_jitter() -> None:
    gateway, _ = _gateway(
        net.HttpPolicy(base_delay=2.0, max_delay=5.0, jitter=0.5), rng=lambda: 1.0
    )
    response = httpx.Response(429)
    assert gateway.retry_delay(response, 1) == pytest.approx(2.0 * 1.5)
    assert gateway.retry_delay(response, 3) == pytest.approx(5.0 * 1.5)  # 8 -> dijepit 5
    assert gateway.retry_delay(
        httpx.Response(429, headers={"Retry-After": "999"}), 1
    ) == pytest.approx(7.5)


def test_retry_after_http_date() -> None:
    gateway, _ = _gateway()
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=10), usegmt=True)
    delay = gateway.retry_delay(httpx.Response(429, headers={"Retry-After": when}), 1)
    assert 5.0 < delay <= 10.0
    assert (
        gateway.retry_delay(httpx.Response(429, headers={"Retry-After": "bukan-tanggal"}), 2) == 2.0
    )


def test_persistent_429_trips_circuit_breaker_for_service_only() -> None:
    gateway, sleeps = _gateway(net.HttpPolicy(max_retries=1))
    always = _client(lambda r: httpx.Response(429))
    with pytest.raises(net.ServiceStopped) as stop:
        gateway.get_json(always, "https://x", {}, "OpenAlex")
    assert "membatasi laju (HTTP 429)" in stop.value.reason
    assert len(sleeps) == 1 and gateway.requests == 2
    # layanan yang sama langsung ditolak tanpa permintaan baru
    with pytest.raises(net.ServiceStopped):
        gateway.get_json(always, "https://x", {}, "OpenAlex")
    assert gateway.requests == 2
    # layanan lain tetap jalan
    ok = _client(lambda r: httpx.Response(200, json={}))
    assert gateway.get_json(ok, "https://y", {}, "Crossref") == {}


@pytest.mark.parametrize("status", [401, 403])
def test_auth_status_stops_service_without_retry(status: int) -> None:
    gateway, sleeps = _gateway()
    with pytest.raises(net.ServiceStopped) as stop:
        gateway.get_json(_client(lambda r: httpx.Response(status)), "https://x", {}, "S")
    assert f"HTTP {status}" in stop.value.reason and sleeps == []


def test_budget_stops_retry_and_reports_exhausted() -> None:
    gateway, _ = _gateway(net.HttpPolicy(max_retries=5, max_requests=2))
    with pytest.raises(net.ServiceStopped):
        gateway.get_json(_client(lambda r: httpx.Response(429)), "https://x", {}, "S")
    assert gateway.requests == 2 and gateway.budget_exhausted


def test_custom_retry_statuses_for_5xx() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] == 1 else httpx.Response(200, json={"a": 1})

    gateway, sleeps = _gateway(net.HttpPolicy(retry_statuses=frozenset({429, 502, 503, 504})))
    assert gateway.get_json(_client(handler), "https://x", {}, "S") == {"a": 1}
    assert sleeps == [1.0]


def test_min_interval_throttles_per_service() -> None:
    now = {"t": 100.0}
    gateway, sleeps = _gateway(net.HttpPolicy(min_interval=0.5), clock=lambda: now["t"])
    client = _client(lambda r: httpx.Response(200, json={}))
    gateway.get_json(client, "https://x", {}, "A")
    now["t"] += 0.2
    gateway.get_json(client, "https://x", {}, "A")  # harus menunggu 0.3 dtk
    gateway.get_json(client, "https://y", {}, "B")  # layanan lain tidak ditahan
    assert sleeps == [pytest.approx(0.3)]


def test_default_policy_matches_fetcher_v02() -> None:
    policy = net.HttpPolicy()
    assert (policy.max_retries, policy.jitter, policy.min_interval) == (2, 0.0, 0.0)
    assert policy.retry_statuses == frozenset({429})
