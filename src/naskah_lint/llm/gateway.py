"""Gerbang HTTP untuk server LLM (loopback secara bawaan).

Berbeda dari ``net.HttpGateway`` (GET, timeout pendek): LLM butuh ``POST`` dan timeout panjang.
Pertimbangan privasi, karena kalimat naskah dan potongan PDF ikut terkirim:

- Endpoint non-loopback ditolak kecuali ``allow_remote=True`` (``--semantic-allow-remote``).
- Redirect tidak pernah diikuti, supaya server lokal tidak bisa mengalihkan teks ke luar.
- Untuk endpoint loopback ``trust_env=False``: variabel ``HTTP(S)_PROXY`` tidak dipakai, jadi
  lalu lintas lokal tidak lewat proxy perusahaan.
- User-Agent tanpa ``mailto`` dan tidak ada telemetri.
"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from naskah_lint import __version__
from naskah_lint.llm.client import EndpointNotAllowed, LlmError, LlmHttpError, LlmUnavailable
from naskah_lint.net import build_ssl_context, redact

DEFAULT_TIMEOUT = 120.0
DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_MAX_FAILURES = 2
_MAX_ERROR_CHARS = 200


def is_loopback_host(host: str) -> bool:
    """True untuk ``localhost`` dan alamat IP loopback. Nama lain dianggap remote (tanpa DNS)."""
    name = host.strip("[]").rstrip(".").lower()
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def normalize_endpoint(endpoint: str, *, allow_remote: bool = False) -> str:
    """Validasi ``endpoint`` dan kembalikan tanpa garis miring penutup.

    Ditolak: skema selain http/https, kredensial di URL, query/fragment (mis. ``api_key=``),
    dan host non-loopback bila ``allow_remote`` False.
    """
    raw = endpoint.strip()
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise EndpointNotAllowed(
            f"Endpoint LLM tidak valid: '{redact(raw)}' (pakai http(s)://host)."
        )
    if parts.username or parts.password:
        raise EndpointNotAllowed("Endpoint LLM tidak boleh memuat kredensial di URL.")
    if parts.query or parts.fragment:
        raise EndpointNotAllowed("Endpoint LLM tidak boleh memuat query atau fragment.")
    try:
        _ = parts.port
    except ValueError as exc:
        raise EndpointNotAllowed("Port endpoint LLM tidak valid.") from exc
    if not allow_remote and not is_loopback_host(parts.hostname):
        raise EndpointNotAllowed(
            f"Endpoint LLM '{parts.hostname}' bukan localhost. Kalimat naskah dan potongan PDF "
            "akan terkirim ke server itu; tambahkan --semantic-allow-remote bila memang "
            "disengaja."
        )
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


class LlmGateway:
    """Klien HTTP JSON untuk satu server LLM, dengan breaker sederhana dan anggaran permintaan.

    Kegagalan koneksi menghentikan gateway untuk sisa run (server tidak aktif tidak akan
    pulih sendiri); timeout beruntun sebanyak ``max_failures`` juga menghentikannya. Sekali
    berhenti, setiap panggilan melempar ``LlmUnavailable`` tanpa menyentuh jaringan.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        allow_remote: bool = False,
        timeout: float = DEFAULT_TIMEOUT,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        max_failures: int = DEFAULT_MAX_FAILURES,
        max_requests: int | None = None,
        headers: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = normalize_endpoint(endpoint, allow_remote=allow_remote)
        hostname = urlsplit(self.base_url).hostname or ""
        self.is_local = is_loopback_host(hostname)
        self.max_failures = max_failures
        self.max_requests = max_requests
        self.requests = 0
        self.errors = 0
        self.last_error: str | None = None
        self.stopped_reason: str | None = None
        self._timeouts = 0
        merged = {"User-Agent": f"naskah-lint/{__version__}", "Accept": "application/json"}
        merged.update(headers or {})
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=connect_timeout),
            headers=merged,
            follow_redirects=False,
            trust_env=not self.is_local,
            verify=build_ssl_context() if self.base_url.startswith("https") else True,
            transport=transport,
        )

    def close(self) -> None:
        """Tutup koneksi."""
        self._client.close()

    def stop(self, reason: str) -> None:
        """Hentikan gateway untuk sisa run; panggilan berikutnya melempar ``LlmUnavailable``."""
        if self.stopped_reason is None:
            self.stopped_reason = reason

    def get_json(self, path: str, *, timeout: float | None = None) -> Any:
        """GET ``base_url + path`` dan kembalikan JSON terurai."""
        return self._request("GET", path, None, timeout)

    def post_json(self, path: str, payload: dict[str, Any], *, timeout: float | None = None) -> Any:
        """POST ``payload`` sebagai JSON ke ``base_url + path`` dan kembalikan JSON terurai."""
        return self._request("POST", path, payload, timeout)

    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None, timeout: float | None
    ) -> Any:
        if self.stopped_reason is not None:
            raise LlmUnavailable(self.stopped_reason)
        if self.max_requests is not None and self.requests >= self.max_requests:
            raise LlmError(f"anggaran {self.max_requests} permintaan LLM per run habis")
        self.requests += 1
        try:
            response = self._client.request(
                method,
                self.base_url + path,
                json=payload,
                timeout=httpx.USE_CLIENT_DEFAULT if timeout is None else timeout,
            )
        except httpx.ConnectError as exc:
            message = f"server LLM di {self.base_url} tidak terjangkau (apakah sudah dijalankan?)"
            self._record(message)
            self.stop(message)
            raise LlmUnavailable(message) from exc
        except httpx.TimeoutException as exc:
            self._timeouts += 1
            message = "server LLM tidak menjawab sebelum batas waktu"
            self._record(message)
            if self._timeouts >= self.max_failures:
                self.stop(f"{message} ({self._timeouts}x berturut-turut)")
            raise LlmError(message) from exc
        except httpx.RequestError as exc:
            message = redact(str(exc)) or type(exc).__name__
            self._record(message)
            raise LlmError(message) from exc
        self._timeouts = 0
        status = response.status_code
        if status in {401, 403}:
            message = f"server LLM menolak akses (HTTP {status}); periksa kunci API"
            self._record(message)
            self.stop(message)
            raise LlmUnavailable(message)
        if status >= 300:  # 3xx tidak diikuti (lihat docstring modul) dan dianggap galat
            detail = _error_detail(response)
            message = f"HTTP {status}" + (f": {detail}" if detail else "")
            self._record(message)
            raise LlmHttpError(status, message)
        try:
            return response.json()
        except ValueError as exc:
            self._record("respons bukan JSON")
            raise LlmError("respons server LLM bukan JSON") from exc

    def _record(self, message: str) -> None:
        self.errors += 1
        self.last_error = message


def _error_detail(response: httpx.Response) -> str:
    """Ambil pesan galat singkat dari badan respons (``{"error": ...}``), tanpa isi lain."""
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        error = error.get("message")
    if not isinstance(error, str):
        return ""
    return redact(error.strip())[:_MAX_ERROR_CHARS]
