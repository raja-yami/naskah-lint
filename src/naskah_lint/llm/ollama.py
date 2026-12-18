"""Adapter Ollama native (``/api/chat``), provider bawaan ``claim_auditor``.

Dipilih dibanding ``/v1`` karena endpoint OpenAI-compatible Ollama tidak menerima ``num_ctx``
per permintaan; konteks bawaan yang kecil bisa memotong prompt tanpa pesan galat.
"""

from __future__ import annotations

from typing import Any

from naskah_lint.llm.client import LlmError, LlmHealth, LlmHttpError, LlmUnavailable
from naskah_lint.llm.gateway import LlmGateway

DEFAULT_ENDPOINT = "http://localhost:11434"
DEFAULT_NUM_CTX = 4096
DEFAULT_SEED = 7
_TAGS_TIMEOUT = 5.0


def _base_name(name: str) -> str:
    return name[: -len(":latest")] if name.endswith(":latest") else name


class OllamaClient:
    """Klien Ollama: suhu 0, seed tetap, ``num_ctx`` eksplisit, keluaran dibatasi JSON schema."""

    provider = "ollama"

    def __init__(
        self,
        gateway: LlmGateway,
        model: str,
        *,
        num_ctx: int = DEFAULT_NUM_CTX,
        seed: int = DEFAULT_SEED,
        keep_alive: str = "5m",
    ) -> None:
        self.gateway = gateway
        self.model = model
        self.num_ctx = num_ctx
        self.seed = seed
        self.keep_alive = keep_alive
        self._digest: str | None = None

    @property
    def model_id(self) -> str:
        """``nama@digest12`` setelah ``health()`` berhasil, selain itu nama model saja."""
        return f"{self.model}@{self._digest[:12]}" if self._digest else self.model

    def health(self) -> LlmHealth:
        """Cek ``/api/tags``: server terjangkau, model terpasang, dan ambil digest-nya."""
        try:
            data = self.gateway.get_json("/api/tags", timeout=_TAGS_TIMEOUT)
        except LlmUnavailable as exc:
            return LlmHealth(False, False, self.model, str(exc))
        except LlmError as exc:
            return LlmHealth(False, False, self.model, str(exc))
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list):
            return LlmHealth(False, False, self.model, "respons /api/tags tidak dikenali")
        for entry in models:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name") or entry.get("model")
            if isinstance(name, str) and _base_name(name) == _base_name(self.model):
                digest = entry.get("digest")
                self._digest = digest if isinstance(digest, str) and digest else None
                return LlmHealth(True, True, self.model_id)
        return LlmHealth(
            True,
            False,
            self.model,
            f"model '{self.model}' belum terpasang di Ollama (jalankan: ollama pull {self.model})",
        )

    def chat_json(
        self, system: str, user: str, schema: dict[str, Any], *, max_tokens: int = 300
    ) -> str:
        """Panggil ``/api/chat`` (tanpa streaming) dan kembalikan ``message.content``."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "format": schema,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": 0,
                "seed": self.seed,
                "num_ctx": self.num_ctx,
                "num_predict": max_tokens,
            },
        }
        try:
            data = self.gateway.post_json("/api/chat", payload)
        except LlmHttpError as exc:
            if exc.status == 404:
                message = (
                    f"model '{self.model}' tidak ditemukan di Ollama "
                    f"(jalankan: ollama pull {self.model})"
                )
                self.gateway.stop(message)
                raise LlmUnavailable(message) from exc
            raise
        if not isinstance(data, dict):
            raise LlmError("respons Ollama tidak dikenali")
        error = data.get("error")
        if isinstance(error, str) and error:
            raise LlmError(f"Ollama: {error[:200]}")
        message_obj = data.get("message")
        content = message_obj.get("content") if isinstance(message_obj, dict) else None
        if not isinstance(content, str):
            raise LlmError("respons Ollama tidak memuat message.content")
        return content
