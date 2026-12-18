"""Pembuat klien LLM dari opsi provider/model/endpoint."""

from __future__ import annotations

import os
from typing import Literal

import httpx

from naskah_lint.llm import ollama, openai_compat
from naskah_lint.llm.client import LlmClient
from naskah_lint.llm.gateway import DEFAULT_TIMEOUT, LlmGateway

Provider = Literal["ollama", "openai"]
PROVIDERS: tuple[Provider, ...] = ("ollama", "openai")
DEFAULT_MODEL = "llama3.1:8b"
API_KEY_ENV = "NASKAH_LINT_LLM_API_KEY"
DEFAULT_ENDPOINTS: dict[Provider, str] = {
    "ollama": ollama.DEFAULT_ENDPOINT,
    "openai": openai_compat.DEFAULT_ENDPOINT,
}


def build_client(
    provider: Provider = "ollama",
    model: str = DEFAULT_MODEL,
    endpoint: str | None = None,
    *,
    allow_remote: bool = False,
    num_ctx: int = ollama.DEFAULT_NUM_CTX,
    timeout: float = DEFAULT_TIMEOUT,
    max_requests: int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> LlmClient:
    """Buat klien untuk ``provider``. Endpoint non-loopback butuh ``allow_remote=True``.

    Kunci API (hanya provider ``openai``) dibaca dari env ``NASKAH_LINT_LLM_API_KEY``, tidak
    pernah dari argumen atau berkas, dan tidak pernah ditulis ke log atau laporan.
    """
    if provider not in PROVIDERS:
        raise ValueError(f"provider LLM tidak dikenal: {provider!r} (pilihan: ollama, openai)")
    headers: dict[str, str] = {}
    key = os.environ.get(API_KEY_ENV, "").strip()
    if provider == "openai" and key:
        headers["Authorization"] = f"Bearer {key}"
    gateway = LlmGateway(
        endpoint or DEFAULT_ENDPOINTS[provider],
        allow_remote=allow_remote,
        timeout=timeout,
        max_requests=max_requests,
        headers=headers,
        transport=transport,
    )
    if provider == "ollama":
        return ollama.OllamaClient(gateway, model, num_ctx=num_ctx)
    return openai_compat.OpenAICompatClient(gateway, model)
