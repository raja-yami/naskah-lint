"""Konfigurasi klien HTTP bersama untuk BibVerifier dan AbstractFetcher.

Semua permintaan jaringan naskah-lint memakai modul ini supaya identitas, SSL, timeout,
dan perlakuan kredensial konsisten:

- User-Agent bawaan: nama aplikasi + versi + URL repo, TANPA email.
- ``NASKAH_LINT_MAILTO`` (opsional, dari env): ditambahkan sebagai ``mailto:<alamat>`` di
  User-Agent dan sebagai parameter ``mailto`` ke OpenAlex/Crossref (polite pool).
- ``OPENALEX_API_KEY`` (opsional, dari env): dikirim sebagai parameter ``api_key`` HANYA ke
  OpenAlex. Kunci tidak pernah ditulis ke log, laporan, cache, atau pesan error
  (lihat ``redact``).
"""

from __future__ import annotations

import os
import random
import re
import ssl
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, NoReturn

import httpx

try:
    import truststore
except ImportError:  # pragma: no cover - optional fallback when truststore is absent
    truststore = None  # type: ignore[assignment]

from naskah_lint import __version__

REPO_URL = "https://github.com/raja-yami/naskah-lint"
MAILTO_ENV = "NASKAH_LINT_MAILTO"
OPENALEX_KEY_ENV = "OPENALEX_API_KEY"
DEFAULT_TIMEOUT = 8.0

_EMAIL = re.compile(r"^[^@\s<>()\"';]+@[^@\s<>()\"';]+\.[^@\s<>()\"';]+$")
_API_KEY_PARAM = re.compile(r"(api_key=)[^&\s'\"]+", re.IGNORECASE)


def mailto() -> str | None:
    """Alamat kontak dari ``NASKAH_LINT_MAILTO`` bila tampak seperti email, selain itu None."""
    value = os.environ.get(MAILTO_ENV, "").strip()
    return value if value and _EMAIL.match(value) else None


def openalex_api_key() -> str | None:
    """Kunci OpenAlex opsional dari ``OPENALEX_API_KEY`` (None bila tidak diatur)."""
    value = os.environ.get(OPENALEX_KEY_ENV, "").strip()
    return value or None


def user_agent() -> str:
    """User-Agent: ``naskah-lint/<versi> (<repo>[; mailto:<alamat>])``."""
    contact = mailto()
    suffix = f"; mailto:{contact}" if contact else ""
    return f"naskah-lint/{__version__} ({REPO_URL}{suffix})"


def build_ssl_context() -> ssl.SSLContext:
    """Create an SSL context using the OS CA store via truststore when available."""
    if truststore is not None:
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ssl.create_default_context()


def make_client(timeout: float = DEFAULT_TIMEOUT, agent: str | None = None) -> httpx.Client:
    """Klien httpx bersama (SSL OS, timeout, redirect, User-Agent tanpa email bawaan)."""
    return httpx.Client(
        timeout=timeout,
        headers={"User-Agent": agent or user_agent()},
        follow_redirects=True,
        verify=build_ssl_context(),
    )


def crossref_params() -> dict[str, str]:
    """Parameter tambahan untuk Crossref (hanya ``mailto`` bila diatur)."""
    contact = mailto()
    return {"mailto": contact} if contact else {}


def openalex_params() -> dict[str, str]:
    """Parameter tambahan untuk OpenAlex: ``mailto`` dan ``api_key`` bila diatur."""
    params = crossref_params()
    key = openalex_api_key()
    if key:
        params["api_key"] = key
    return params


def redact(text: str) -> str:
    """Hapus kunci API dari teks (pesan error httpx memuat URL lengkap beserta query)."""
    cleaned = _API_KEY_PARAM.sub(r"\1***", text)
    key = openalex_api_key()
    if key:
        cleaned = cleaned.replace(key, "***")
    return cleaned


# ---- batas laju, backoff, dan circuit breaker ------------------------------------------


class _Failed:
    """Penanda singleton: permintaan gagal (timeout/jaringan/HTTP galat/JSON rusak)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "FAILED"


FAILED = _Failed()


class ServiceStopped(Exception):
    """Layanan dihentikan untuk sisa run (akses ditolak atau laju terus dibatasi)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class BudgetExhausted(ServiceStopped):
    "Anggaran permintaan per run habis; bukan kesalahan layanan, jadi breaker tidak dipasang."


@dataclass(frozen=True)
class HttpPolicy:
    """Kebijakan permintaan: retry/backoff, throttle antarpermintaan, dan anggaran per run.

    Bawaan sengaja konservatif dan setara perilaku AbstractFetcher v0.2: retry hanya untuk
    HTTP 429, tanpa jitter dan tanpa throttle. ``max_requests=None`` berarti tanpa anggaran.
    """

    max_retries: int = 2
    base_delay: float = 1.0
    max_delay: float = 30.0
    jitter: float = 0.0
    min_interval: float = 0.0
    max_requests: int | None = None
    retry_statuses: frozenset[int] = frozenset({429})
    stop_statuses: frozenset[int] = frozenset({401, 403})


class HttpGateway:
    """GET JSON dengan throttle per layanan, backoff, anggaran, dan circuit breaker.

    Satu instance dibuat per run. ``sleep``, ``clock``, dan ``rng`` bisa disuntik untuk tes.
    Hasil ``get_json``: JSON terurai, ``None`` bila HTTP 404, ``FAILED`` bila gagal, atau
    ``ServiceStopped`` bila layanan dihentikan (dan tetap berhenti untuk sisa run).
    """

    def __init__(
        self,
        policy: HttpPolicy | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self.policy = policy or HttpPolicy()
        self._sleep = sleep
        self._clock = clock
        self._rng = rng
        self._last_request: dict[str, float] = {}
        self.stopped: dict[str, str] = {}
        self.requests = 0
        self.errors = 0
        self.last_error: str | None = None

    @property
    def budget_exhausted(self) -> bool:
        """True bila jumlah permintaan sudah mencapai ``policy.max_requests``."""
        limit = self.policy.max_requests
        return limit is not None and self.requests >= limit

    def get_json(self, client: httpx.Client, url: str, params: dict[str, str], service: str) -> Any:
        """GET ``url`` untuk ``service``; lihat docstring kelas untuk arti hasilnya."""
        if service in self.stopped:
            raise ServiceStopped(self.stopped[service])
        if self.budget_exhausted:
            raise BudgetExhausted(f"anggaran {self.policy.max_requests} permintaan per run habis")
        attempt = 0
        while True:
            self._throttle(service)
            self.requests += 1
            try:
                response = client.get(url, params=params)
            except httpx.TimeoutException:
                return self._fail("timeout")
            except httpx.RequestError as exc:
                return self._fail(redact(str(exc)) or type(exc).__name__)
            status = response.status_code
            if status == 404:
                return None
            if status in self.policy.stop_statuses:
                self._stop(
                    service,
                    f"{service} menolak akses (HTTP {status}; "
                    "kunci API tidak sah atau kuota habis)",
                )
            if status in self.policy.retry_statuses:
                if attempt >= self.policy.max_retries or self.budget_exhausted:
                    what = "membatasi laju" if status == 429 else "bermasalah"
                    self._stop(service, f"{service} {what} (HTTP {status}) setelah backoff")
                attempt += 1
                self._sleep(self.retry_delay(response, attempt))
                continue
            if status >= 400:
                return self._fail(f"HTTP {status}")
            try:
                return response.json()
            except ValueError:
                return self._fail("respons bukan JSON")

    def retry_delay(self, response: httpx.Response, attempt: int) -> float:
        """Jeda sebelum retry ke-``attempt``: ``Retry-After`` bila ada, selain itu eksponensial."""
        policy = self.policy
        header = response.headers.get("Retry-After", "").strip()
        delay = _parse_retry_after(header)
        if delay is None:
            delay = policy.base_delay * (2 ** (attempt - 1))
        delay = min(policy.max_delay, max(0.0, delay))
        if policy.jitter > 0:
            delay *= 1.0 + policy.jitter * self._rng()
        return delay

    def _throttle(self, service: str) -> None:
        interval = self.policy.min_interval
        if interval > 0:
            last = self._last_request.get(service)
            if last is not None:
                wait = interval - (self._clock() - last)
                if wait > 0:
                    self._sleep(wait)
            self._last_request[service] = self._clock()

    def _fail(self, message: str) -> _Failed:
        self.errors += 1
        self.last_error = message
        return FAILED

    def _stop(self, service: str, reason: str) -> NoReturn:
        self.stopped[service] = reason
        raise ServiceStopped(reason)


def _parse_retry_after(value: str) -> float | None:
    """Urai ``Retry-After`` (detik atau tanggal HTTP) menjadi detik; None bila tak terbaca."""
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return (when - datetime.now(UTC)).total_seconds()
