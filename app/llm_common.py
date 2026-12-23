"""Shared types for the cloud and local LLM providers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class LlmError(Exception):
    """An LLM failure with a stable error code for the API envelope."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


@dataclass
class ChatResult:
    content: str
    model: str
    finish_reason: str
    elapsed_ms: int
    usage: dict[str, int] = field(default_factory=dict)
    provider: str = "cloud"

    def as_meta(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "elapsedMs": self.elapsed_ms,
            "usage": self.usage,
            "finishReason": self.finish_reason,
        }
