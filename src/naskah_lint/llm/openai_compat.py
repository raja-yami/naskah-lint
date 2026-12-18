"""Adapter OpenAI-compatible (``/chat/completions``) untuk LM Studio, llama.cpp, vLLM, dll.

Endpoint harus menyertakan prefiks versi (mis. ``http://localhost:1234/v1``). Kunci API
opsional dikirim sebagai ``Authorization: Bearer`` hanya ke endpoint yang dikonfigurasi.
"""

from __future__ import annotations

from typing import Any

from naskah_lint.llm.client import LlmError, LlmHealth, LlmHttpError, LlmUnavailable
from naskah_lint.llm.gateway import LlmGateway

DEFAULT_ENDPOINT = "http://localhost:1234/v1"
DEFAULT_SEED = 7
_MODELS_TIMEOUT = 5.0


class OpenAICompatClient:
    """Klien OpenAI-compatible: suhu 0, seed tetap, ``response_format`` JSON schema."""

    provider = "openai"

    def __init__(self, gateway: LlmGateway, model: str, *, seed: int = DEFAULT_SEED) -> None:
        self.gateway = gateway
        self.model = model
        self.seed = seed

    @property
    def model_id(self) -> str:
        """Nama model (server OpenAI-compatible umumnya tidak menyediakan digest)."""
        return self.model

    def health(self) -> LlmHealth:
        """Cek ``/models``; tanpa endpoint itu server dianggap terjangkau (model tak dicek)."""
        try:
            data = self.gateway.get_json("/models", timeout=_MODELS_TIMEOUT)
        except LlmHttpError as exc:
            if exc.status in {404, 405}:
                return LlmHealth(True, True, self.model_id, "daftar model tidak tersedia")
            return LlmHealth(False, False, self.model_id, str(exc))
        except LlmError as exc:
            return LlmHealth(False, False, self.model_id, str(exc))
        entries = data.get("data") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return LlmHealth(False, False, self.model_id, "respons /models tidak dikenali")
        ids = {e.get("id") for e in entries if isinstance(e, dict)}
        if self.model in ids:
            return LlmHealth(True, True, self.model_id)
        return LlmHealth(
            True, False, self.model_id, f"model '{self.model}' tidak ada di daftar server"
        )

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        """Panggil ``/chat/completions`` dan kembalikan ``choices[0].message.content``."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "seed": self.seed,
            "max_tokens": max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "claim_verdict", "strict": True, "schema": schema},
            },
        }
        try:
            data = self.gateway.post_json("/chat/completions", payload)
        except LlmHttpError as exc:
            if exc.status == 404:
                message = f"endpoint atau model '{self.model}' tidak ditemukan di server LLM"
                self.gateway.stop(message)
                raise LlmUnavailable(message) from exc
            raise
        choices = data.get("choices") if isinstance(data, dict) else None
        first = choices[0] if isinstance(choices, list) and choices else None
        message_obj = first.get("message") if isinstance(first, dict) else None
        content = message_obj.get("content") if isinstance(message_obj, dict) else None
        if not isinstance(content, str):
            raise LlmError("respons server LLM tidak memuat choices[0].message.content")
        return content
