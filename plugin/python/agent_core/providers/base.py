"""LLM Provider interfaces for Agent Runtime v3."""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Any, Callable, Optional


@dataclass
class ProviderUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0

    def to_dict(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cached_tokens": self.cached_tokens,
        }


@dataclass
class ProviderTurn:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: ProviderUsage = field(default_factory=ProviderUsage)
    cancelled: bool = False


StreamCallback = Callable[[str, Any], None]


class BaseProvider:
    """Base contract for streaming, tool-capable LLM providers."""

    name: str = "base"
    supports_thinking: bool = False
    supports_tools: bool = True
    supports_vision: bool = True

    def stream_turn(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: Optional[list[dict[str, Any]]] = None,
        effort: str = "none",
        on_chunk: Optional[StreamCallback] = None,
        cancel_event: Optional[threading.Event] = None,
        max_tokens: Optional[int] = None,
    ) -> ProviderTurn:
        raise NotImplementedError
