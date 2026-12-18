"""Klien LLM lokal-pertama untuk ``claim_auditor`` (v0.4, Fase 1; belum terhubung ke CLI).

Modul ini tidak diimpor oleh jalur ``check`` biasa; hanya ``--semantic`` (Fase 3) yang akan
memuatnya secara malas, sehingga tanpa flag itu tidak ada impor atau panggilan LLM.
"""

from naskah_lint.llm.client import (
    EndpointNotAllowed,
    LlmClient,
    LlmError,
    LlmHealth,
    LlmHttpError,
    LlmUnavailable,
)

__all__ = [
    "EndpointNotAllowed",
    "LlmClient",
    "LlmError",
    "LlmHealth",
    "LlmHttpError",
    "LlmUnavailable",
]
