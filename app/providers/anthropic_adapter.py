"""Adapter for Claude models through the official Anthropic SDK.

Params read from the model config:
- max_output_tokens (int): the limit on the answer, thinking included.
- effort ("low" | "medium" | "high" | "xhigh" | "max"): how much the model
  works on the answer. Left to the API default when absent.

The adapter sends no thinking setting, so current Claude models use adaptive
thinking, their default. It sends no sampling settings (temperature, top_p,
top_k): current Claude models reject them.

Refusal fallbacks are not used. A fallback would answer with a second model
inside one conversation, and the study compares models (docs/DECISIONS.md).
A refusal ends the answer and is reported as stop_reason "refusal".
"""

from collections.abc import AsyncIterator
from typing import Any

import anthropic

from app.providers.base import (
    REQUEST_TIMEOUT_SECONDS,
    ChatRequest,
    Finished,
    ProviderError,
    StreamEvent,
    TextDelta,
)

# Thinking counts toward the limit, so the default is higher than for other providers.
DEFAULT_MAX_OUTPUT_TOKENS = 8000
EFFORTS = ("low", "medium", "high", "xhigh", "max")


class AnthropicAdapter:
    def __init__(self, api_key: str, *, client: Any | None = None) -> None:
        # Typed as Any because tests pass a stand-in client.
        self._client: Any = client or anthropic.AsyncAnthropic(
            api_key=api_key, timeout=REQUEST_TIMEOUT_SECONDS
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        messages = [{"role": message.role, "content": message.text} for message in request.messages]
        extra: dict[str, Any] = {}
        effort = request.params.get("effort")
        if effort in EFFORTS:
            extra["output_config"] = {"effort": effort}
        max_tokens = (
            request.max_output_tokens
            if "max_output_tokens" in request.params
            else DEFAULT_MAX_OUTPUT_TOKENS
        )
        try:
            async with self._client.messages.stream(
                model=request.model_name,
                max_tokens=max_tokens,
                system=request.system,
                messages=messages,
                **extra,
            ) as stream:
                async for text in stream.text_stream:
                    if text:
                        yield TextDelta(text)
                final = await stream.get_final_message()
        except anthropic.APIError as error:
            raise ProviderError(f"Anthropic API call failed: {error}") from error
        yield Finished(
            served_model=final.model,
            input_tokens=final.usage.input_tokens,
            output_tokens=final.usage.output_tokens,
            stop_reason=final.stop_reason,
        )
