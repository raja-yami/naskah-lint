"""Kontrak klien LLM untuk ``claim_auditor`` (v0.4, Fase 1: fondasi, belum dipakai analyzer).

Klien hanya mengembalikan teks mentah dari model; validasi JSON, pemeriksaan kutipan, dan
penurunan ke ``insufficient_evidence`` dilakukan oleh auditor (Fase 3), sehingga hasil
mentah bisa di-cache dan divalidasi ulang tanpa memanggil model lagi.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class LlmError(Exception):
    """Galat klien LLM. Pesannya aman ditampilkan ke pengguna (tanpa kunci atau isi naskah)."""


class LlmUnavailable(LlmError):
    """Server/model tidak bisa dipakai dan tidak akan pulih pada run ini (berlaku sisa run)."""


class LlmHttpError(LlmError):
    """Server menjawab dengan status HTTP galat."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class EndpointNotAllowed(LlmError):
    """Endpoint ditolak kebijakan keamanan (bukan loopback tanpa izin, atau bentuk URL salah)."""


@dataclass(frozen=True)
class LlmHealth:
    """Hasil pengecekan server: terjangkau, model tersedia, dan identitas model untuk cache."""

    reachable: bool
    model_available: bool
    model_id: str
    detail: str = ""

    @property
    def usable(self) -> bool:
        """True bila server terjangkau dan model yang diminta tersedia."""
        return self.reachable and self.model_available


class LlmClient(Protocol):
    """Antarmuka minimal provider LLM. Adapter baru cukup memenuhi dua metode ini."""

    provider: str
    model: str

    @property
    def model_id(self) -> str:
        """Identitas model untuk kunci cache (nama, plus digest bila server menyediakannya)."""
        ...

    def health(self) -> LlmHealth:
        """Cek server dan ketersediaan model tanpa menghasilkan teks."""
        ...

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        """Kirim satu giliran dan kembalikan teks mentah yang dibatasi ``schema`` (JSON)."""
        ...
