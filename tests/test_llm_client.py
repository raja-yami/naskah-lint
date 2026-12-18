"""Tes klien LLM (v0.4 Fase 1): kebijakan endpoint, gateway, adapter Ollama/OpenAI-compatible.

Semua tes memakai ``httpx.MockTransport``; tidak ada jaringan dan tidak ada server LLM nyata.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from naskah_lint.llm.client import (
    EndpointNotAllowed,
    LlmClient,
    LlmError,
    LlmHttpError,
    LlmUnavailable,
)
from naskah_lint.llm.factory import build_client
from naskah_lint.llm.gateway import LlmGateway, is_loopback_host, normalize_endpoint
from naskah_lint.llm.ollama import OllamaClient
from naskah_lint.llm.openai_compat import OpenAICompatClient

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"verdict": {"type": "string"}},
    "required": ["verdict"],
}


class Recorder:
    """Transport tiruan: mencatat permintaan dan menjawab lewat ``handler``."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        result = self.handler(request)
        if isinstance(result, Exception):
            raise result
        assert isinstance(result, httpx.Response)
        return result


def gateway_for(
    handler: Any, endpoint: str = "http://localhost:11434", **kw: Any
) -> tuple[LlmGateway, Recorder]:
    recorder = Recorder(handler)
    return LlmGateway(endpoint, transport=httpx.MockTransport(recorder), **kw), recorder


# ---- kebijakan endpoint ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["localhost", "LOCALHOST", "127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost."]
)
def test_loopback_hosts(host: str) -> None:
    assert is_loopback_host(host)


@pytest.mark.parametrize(
    "host", ["example.com", "localhost.evil.com", "192.168.1.5", "10.0.0.1", "0.0.0.0", ""]
)
def test_non_loopback_hosts(host: str) -> None:
    assert not is_loopback_host(host)


def test_normalize_accepts_loopback_and_strips_slash() -> None:
    assert normalize_endpoint("http://localhost:11434/") == "http://localhost:11434"
    assert normalize_endpoint("http://[::1]:1234/v1/") == "http://[::1]:1234/v1"


def test_normalize_rejects_remote_without_flag_and_accepts_with_flag() -> None:
    with pytest.raises(EndpointNotAllowed, match="--semantic-allow-remote"):
        normalize_endpoint("https://llm.example.com/v1")
    assert (
        normalize_endpoint("https://llm.example.com/v1", allow_remote=True)
        == "https://llm.example.com/v1"
    )


@pytest.mark.parametrize(
    "url",
    [
        "ftp://localhost/x",
        "localhost:11434",
        "http://",
        "http://user:pw@localhost:11434",
        "http://localhost:11434/v1?api_key=SECRET",
        "http://localhost:11434/#frag",
        "http://localhost:notaport",
    ],
)
def test_normalize_rejects_malformed(url: str) -> None:
    with pytest.raises(EndpointNotAllowed) as info:
        normalize_endpoint(url, allow_remote=True)
    assert "SECRET" not in str(info.value)


def test_gateway_refuses_remote_by_default() -> None:
    with pytest.raises(EndpointNotAllowed):
        LlmGateway("http://example.com:11434")


def test_gateway_never_trusts_env_for_loopback_and_does_not_follow_redirects() -> None:
    local = LlmGateway("http://localhost:11434")
    remote = LlmGateway("https://llm.example.com", allow_remote=True)
    assert local.is_local and not local._client.trust_env
    assert not remote.is_local and remote._client.trust_env
    assert not local._client.follow_redirects and not remote._client.follow_redirects


def test_redirect_to_other_host_is_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(307, headers={"Location": "http://evil.example.com/steal"})

    gateway, recorder = gateway_for(handler)
    with pytest.raises(LlmHttpError) as info:
        gateway.post_json("/api/chat", {"x": 1})
    assert info.value.status == 307
    assert [r.url.host for r in recorder.requests] == ["localhost"]


# ---- gateway ---------------------------------------------------------------------------------


def test_connect_error_stops_gateway_without_more_requests() -> None:
    gateway, recorder = gateway_for(lambda r: httpx.ConnectError("refused", request=r))
    with pytest.raises(LlmUnavailable, match="tidak terjangkau"):
        gateway.get_json("/api/tags")
    assert gateway.stopped_reason is not None
    with pytest.raises(LlmUnavailable):
        gateway.post_json("/api/chat", {})
    assert len(recorder.requests) == 1


def test_repeated_timeouts_stop_gateway_but_success_resets_counter() -> None:
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response | Exception:
        state["n"] += 1
        if state["n"] in {1, 3, 4}:
            return httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"ok": True})

    gateway, recorder = gateway_for(handler, max_failures=2)
    with pytest.raises(LlmError):
        gateway.get_json("/x")  # n=1: timeout pertama
    assert gateway.get_json("/x") == {"ok": True}  # n=2: sukses, hitungan direset
    with pytest.raises(LlmError):
        gateway.get_json("/x")  # n=3: timeout pertama lagi
    assert gateway.stopped_reason is None
    with pytest.raises(LlmError):
        gateway.get_json("/x")  # n=4: timeout kedua beruntun -> berhenti
    assert gateway.stopped_reason is not None
    with pytest.raises(LlmUnavailable):
        gateway.get_json("/x")  # tidak menyentuh transport
    assert len(recorder.requests) == 4


@pytest.mark.parametrize("status", [401, 403])
def test_access_denied_stops_gateway(status: int) -> None:
    gateway, _ = gateway_for(lambda r: httpx.Response(status, json={"error": "no"}))
    with pytest.raises(LlmUnavailable, match=str(status)):
        gateway.get_json("/x")
    assert gateway.stopped_reason is not None


def test_http_error_carries_status_and_short_error_detail() -> None:
    long_error = "x" * 500
    gateway, _ = gateway_for(lambda r: httpx.Response(500, json={"error": long_error}))
    with pytest.raises(LlmHttpError) as info:
        gateway.post_json("/api/chat", {})
    assert info.value.status == 500
    assert len(str(info.value)) < 230
    assert gateway.stopped_reason is None


def test_non_json_response_is_llm_error() -> None:
    gateway, _ = gateway_for(lambda r: httpx.Response(200, text="<html>"))
    with pytest.raises(LlmError, match="bukan JSON"):
        gateway.get_json("/x")


def test_request_budget() -> None:
    gateway, recorder = gateway_for(lambda r: httpx.Response(200, json={}), max_requests=1)
    gateway.get_json("/x")
    with pytest.raises(LlmError, match="anggaran"):
        gateway.get_json("/x")
    assert len(recorder.requests) == 1


def test_user_agent_has_no_mailto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NASKAH_LINT_MAILTO", "saya@example.com")
    gateway, recorder = gateway_for(lambda r: httpx.Response(200, json={}))
    gateway.get_json("/x")
    agent = recorder.requests[0].headers["user-agent"]
    assert agent.startswith("naskah-lint/") and "saya@example.com" not in agent


# ---- Ollama ----------------------------------------------------------------------------------


def ollama_tags(*names: tuple[str, str]) -> httpx.Response:
    return httpx.Response(
        200, json={"models": [{"name": n, "model": n, "digest": d} for n, d in names]}
    )


def test_ollama_health_matches_latest_and_builds_model_id() -> None:
    digest = "ab" * 32
    gateway, _ = gateway_for(lambda r: ollama_tags(("llama3.1:8b", digest), ("qwen2.5:3b", "cd")))
    client = OllamaClient(gateway, "llama3.1:8b")
    assert client.model_id == "llama3.1:8b"  # sebelum health
    health = client.health()
    assert health.usable and health.model_id == f"llama3.1:8b@{digest[:12]}"
    assert client.model_id == health.model_id

    gateway2, _ = gateway_for(lambda r: ollama_tags(("mistral:latest", "ef" * 32)))
    assert OllamaClient(gateway2, "mistral").health().usable


def test_ollama_health_model_missing_and_unreachable() -> None:
    gateway, _ = gateway_for(lambda r: ollama_tags(("qwen2.5:3b", "cd")))
    health = OllamaClient(gateway, "llama3.1:8b").health()
    assert health.reachable and not health.model_available and not health.usable
    assert "ollama pull llama3.1:8b" in health.detail

    down, _ = gateway_for(lambda r: httpx.ConnectError("refused", request=r))
    health = OllamaClient(down, "llama3.1:8b").health()
    assert not health.reachable and "tidak terjangkau" in health.detail


def test_ollama_chat_json_payload_and_content() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"role": "assistant", "content": '{"v": 1}'}})

    gateway, recorder = gateway_for(handler)
    client = OllamaClient(gateway, "llama3.1:8b", num_ctx=8192)
    assert client.chat_json("sistem", "pengguna", SCHEMA, max_tokens=123) == '{"v": 1}'
    request = recorder.requests[0]
    assert request.url.path == "/api/chat"
    body = json.loads(request.content)
    assert body["model"] == "llama3.1:8b"
    assert body["stream"] is False
    assert body["format"] == SCHEMA
    assert body["messages"] == [
        {"role": "system", "content": "sistem"},
        {"role": "user", "content": "pengguna"},
    ]
    assert body["options"] == {"temperature": 0, "seed": 7, "num_ctx": 8192, "num_predict": 123}


def test_ollama_chat_model_not_found_stops_gateway() -> None:
    gateway, recorder = gateway_for(
        lambda r: httpx.Response(404, json={"error": "model 'x' not found"})
    )
    client = OllamaClient(gateway, "x")
    with pytest.raises(LlmUnavailable, match="ollama pull x"):
        client.chat_json("s", "u", SCHEMA)
    with pytest.raises(LlmUnavailable):
        client.chat_json("s", "u", SCHEMA)
    assert len(recorder.requests) == 1


@pytest.mark.parametrize(
    "body", [[], {"message": {}}, {"message": {"content": 5}}, {"error": "boom"}, {}]
)
def test_ollama_chat_rejects_unexpected_shapes(body: Any) -> None:
    gateway, _ = gateway_for(lambda r: httpx.Response(200, json=body))
    with pytest.raises(LlmError):
        OllamaClient(gateway, "m").chat_json("s", "u", SCHEMA)


# ---- OpenAI-compatible -----------------------------------------------------------------------


def test_openai_chat_json_payload_and_content() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"v": 2}'}}]})

    gateway, recorder = gateway_for(handler, endpoint="http://localhost:1234/v1")
    client = OpenAICompatClient(gateway, "qwen2.5-7b")
    assert client.chat_json("s", "u", SCHEMA, max_tokens=50) == '{"v": 2}'
    request = recorder.requests[0]
    assert request.url.path == "/v1/chat/completions"
    body = json.loads(request.content)
    assert body["temperature"] == 0 and body["max_tokens"] == 50 and body["seed"] == 7
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA


def test_openai_health_variants() -> None:
    ok, _ = gateway_for(
        lambda r: httpx.Response(200, json={"data": [{"id": "m1"}]}),
        endpoint="http://localhost:1234/v1",
    )
    assert OpenAICompatClient(ok, "m1").health().usable
    assert not OpenAICompatClient(ok, "m2").health().usable

    no_models, _ = gateway_for(
        lambda r: httpx.Response(404, json={}), endpoint="http://localhost:1234/v1"
    )
    health = OpenAICompatClient(no_models, "m1").health()
    assert health.usable and "tidak tersedia" in health.detail

    down, _ = gateway_for(
        lambda r: httpx.ConnectError("x", request=r), endpoint="http://localhost:1234/v1"
    )
    assert not OpenAICompatClient(down, "m1").health().reachable


def test_openai_rejects_unexpected_shape() -> None:
    gateway, _ = gateway_for(lambda r: httpx.Response(200, json={"choices": []}))
    with pytest.raises(LlmError):
        OpenAICompatClient(gateway, "m").chat_json("s", "u", SCHEMA)


# ---- factory ---------------------------------------------------------------------------------


def test_factory_defaults_and_protocol_conformance() -> None:
    client: LlmClient = build_client()
    assert client.provider == "ollama" and client.model == "llama3.1:8b"
    other: LlmClient = build_client("openai", "m")
    assert other.provider == "openai"


def test_factory_refuses_remote_and_unknown_provider() -> None:
    with pytest.raises(EndpointNotAllowed):
        build_client("openai", "m", "https://api.example.com/v1")
    assert build_client("openai", "m", "https://api.example.com/v1", allow_remote=True)
    with pytest.raises(ValueError, match="provider"):
        build_client("nope")  # type: ignore[arg-type]


def test_api_key_only_for_openai_and_only_as_bearer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NASKAH_LINT_LLM_API_KEY", "sk-rahasia")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "m"}], "models": []})

    transport = httpx.MockTransport(handler)
    build_client("openai", "m", transport=transport).health()
    build_client("ollama", "m", transport=transport).health()
    assert seen[0].headers.get("authorization") == "Bearer sk-rahasia"
    assert "authorization" not in seen[1].headers
    assert all("sk-rahasia" not in str(r.url) for r in seen)


# ---- non-regresi: tanpa --semantic tidak ada impor LLM ----------------------------------------


def test_default_cli_import_does_not_load_llm_modules() -> None:
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    code = (
        "import sys, naskah_lint.cli, naskah_lint.pipeline;"
        "bad = [m for m in sys.modules if m.startswith('naskah_lint.llm')];"
        "print(bad); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
