"""The interface that every model provider adapter implements.

The chat service is the only caller (AGENTS.md, safety layer rules). An adapter
turns one request into a stream of text and then reports what the provider
said about the call. It knows nothing about consent, the red-flag check or
identity masking; the chat service applies those around it.
"""

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

DEFAULT_MAX_OUTPUT_TOKENS = 4096
# Seconds to wait for a provider before the call counts as failed.
REQUEST_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True)
class ChatRequest:
    model_name: str
    system: str
    messages: tuple[ChatMessage, ...]
    # Settings from the model config, for example {"max_output_tokens": 2000}.
    # Each adapter documents the keys that it reads and ignores the rest.
    params: Mapping[str, Any] = field(default_factory=dict)

    @property
    def max_output_tokens(self) -> int:
        value = self.params.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS)
        return (
            int(value)
            if isinstance(value, int | float) and value > 0
            else (DEFAULT_MAX_OUTPUT_TOKENS)
        )


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class Finished:
    """What the provider reported about the call. Every field may be missing."""

    served_model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None


StreamEvent = TextDelta | Finished


class ProviderError(Exception):
    """The model call failed or could not be made.

    The message may name the provider or the model, so it goes to the server
    log and to admins only. Testers get a fixed sentence from the chat service.
    """


class ProviderAdapter(Protocol):
    def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        """Yield TextDelta events as text arrives, then at most one Finished."""
        ...
