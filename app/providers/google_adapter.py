"""Adapter for Gemini models through the official Google Gen AI SDK.

Params read from the model config:
- max_output_tokens (int): sent when present.
- temperature (number): sent when present.
"""

from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import errors, types

from app.providers.base import (
    REQUEST_TIMEOUT_SECONDS,
    ChatRequest,
    Finished,
    ProviderError,
    StreamEvent,
    TextDelta,
)


class GoogleAdapter:
    def __init__(self, api_key: str, *, client: Any | None = None) -> None:
        # Typed as Any because tests pass a stand-in client.
        self._client: Any = client or genai.Client(
            api_key=api_key,
            # The SDK takes the timeout in milliseconds.
            http_options=types.HttpOptions(timeout=int(REQUEST_TIMEOUT_SECONDS * 1000)),
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        contents = [
            types.Content(
                # The Gemini API calls the assistant role "model".
                role="user" if message.role == "user" else "model",
                parts=[types.Part.from_text(text=message.text)],
            )
            for message in request.messages
        ]
        config = types.GenerateContentConfig(system_instruction=request.system)
        if "max_output_tokens" in request.params:
            config.max_output_tokens = request.max_output_tokens
        if "temperature" in request.params:
            config.temperature = float(request.params["temperature"])

        served_model: str | None = None
        stop_reason: str | None = None
        input_tokens: int | None = None
        output_tokens: int | None = None
        try:
            stream = await self._client.aio.models.generate_content_stream(
                model=request.model_name, contents=contents, config=config
            )
            async for chunk in stream:
                if chunk.model_version:
                    served_model = chunk.model_version
                if chunk.usage_metadata is not None:
                    input_tokens = chunk.usage_metadata.prompt_token_count
                    output_tokens = chunk.usage_metadata.candidates_token_count
                for candidate in chunk.candidates or []:
                    if candidate.finish_reason is not None:
                        reason = candidate.finish_reason
                        stop_reason = str(getattr(reason, "name", reason)).lower()
                if chunk.text:
                    yield TextDelta(chunk.text)
        except errors.APIError as error:
            raise ProviderError(f"Gemini API call failed: {error}") from error
        yield Finished(
            served_model=served_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            stop_reason=stop_reason,
        )
