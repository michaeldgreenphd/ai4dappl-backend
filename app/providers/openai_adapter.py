"""Adapter for the Chat Completions API, through the official OpenAI SDK.

One class serves two providers:
- openai: the OpenAI API.
- openai_compatible: any server that offers the same API at another base URL,
  for example Ollama, vLLM or OpenRouter. base_url is required. A key is
  optional, because a local server often needs none.

Params read from the model config:
- max_output_tokens (int): sent as max_completion_tokens to OpenAI and as
  max_tokens to a compatible server. Not sent when absent.
- temperature (number), reasoning_effort (string): sent when present.
- include_usage (bool, default true): ask for token counts at the end of the
  stream. Set it to false for a server that rejects stream_options.
"""

from collections.abc import AsyncIterator
from typing import Any

import openai

from app.providers.base import (
    REQUEST_TIMEOUT_SECONDS,
    ChatRequest,
    Finished,
    ProviderError,
    StreamEvent,
    TextDelta,
)

# The SDK needs a non-empty key. A local server ignores it.
NO_KEY = "no-key-needed"


class OpenAIAdapter:
    def __init__(
        self,
        api_key: str | None,
        *,
        base_url: str | None = None,
        compatible: bool = False,
        client: Any | None = None,
    ) -> None:
        self._compatible = compatible
        # Typed as Any because tests pass a stand-in client.
        self._client: Any = client or openai.AsyncOpenAI(
            api_key=api_key or NO_KEY, base_url=base_url, timeout=REQUEST_TIMEOUT_SECONDS
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        messages: list[dict[str, str]] = [{"role": "system", "content": request.system}]
        messages += [
            {"role": message.role, "content": message.text} for message in request.messages
        ]
        extra: dict[str, Any] = {}
        if "max_output_tokens" in request.params:
            key = "max_tokens" if self._compatible else "max_completion_tokens"
            extra[key] = request.max_output_tokens
        for key in ("temperature", "reasoning_effort"):
            if key in request.params:
                extra[key] = request.params[key]
        if request.params.get("include_usage", True):
            extra["stream_options"] = {"include_usage": True}

        served_model: str | None = None
        stop_reason: str | None = None
        input_tokens: int | None = None
        output_tokens: int | None = None
        try:
            stream = await self._client.chat.completions.create(
                model=request.model_name, messages=messages, stream=True, **extra
            )
            async for chunk in stream:
                if chunk.model:
                    served_model = chunk.model
                if chunk.usage is not None:
                    input_tokens = chunk.usage.prompt_tokens
                    output_tokens = chunk.usage.completion_tokens
                for choice in chunk.choices:
                    if choice.delta is not None and choice.delta.content:
                        yield TextDelta(choice.delta.content)
                    if choice.finish_reason:
                        stop_reason = choice.finish_reason
        except openai.APIError as error:
            raise ProviderError(f"Chat Completions call failed: {error}") from error
        yield Finished(
            served_model=served_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            stop_reason=stop_reason,
        )
