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
import re
import ssl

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
