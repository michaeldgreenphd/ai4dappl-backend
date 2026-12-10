"""Provider adapters. No test here makes a network call: the live adapters run
against stand-in SDK clients, and each test checks that the arguments the
adapter sends are arguments that the installed SDK accepts."""

import inspect
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import openai
import pytest
from google import genai
from google.genai import errors as google_errors

from app.config import Settings
from app.enums import Provider
from app.models import ModelConfig
from app.providers.anthropic_adapter import AnthropicAdapter
from app.providers.base import (
    ChatMessage,
    ChatRequest,
    Finished,
    ProviderError,
    StreamEvent,
    TextDelta,
)
from app.providers.google_adapter import GoogleAdapter
from app.providers.mock import STYLES, TEST_NOTICE, MockAdapter, canned_answer
from app.providers.openai_adapter import OpenAIAdapter
from app.providers.registry import ProviderRegistry, unusable_reason

MESSAGES = (
    ChatMessage("user", "My knee hurts."),
    ChatMessage("assistant", "How long has it hurt?"),
    ChatMessage("user", "Two days."),
)


def request(model: str = "some-model", **params: Any) -> ChatRequest:
    return ChatRequest(model_name=model, system="Be careful.", messages=MESSAGES, params=params)


async def collect(stream: AsyncIterator[StreamEvent]) -> tuple[str, Finished | None]:
    text, finished = "", None
    async for event in stream:
        if isinstance(event, TextDelta):
            text += event.text
        else:
            finished = event
    return text, finished


def accepts(method: Any, kwargs: dict[str, Any]) -> None:
    """Fail when the installed SDK method does not take these keyword arguments."""
    inspect.signature(method).bind(**kwargs)


# --- mock ------------------------------------------------------------------


@pytest.mark.parametrize("style", STYLES)
async def test_mock_streams_its_canned_answer(style: str) -> None:
    text, finished = await collect(MockAdapter().stream(request(style)))
    assert text == canned_answer(style, "Two days.")
    assert text.startswith(TEST_NOTICE)
    assert finished is not None
    assert finished.stop_reason == "end_turn"
    assert finished.output_tokens == len(text.split(" "))


async def test_mock_styles_differ_and_are_repeatable() -> None:
    careful, _ = await collect(MockAdapter().stream(request("careful")))
    brief, _ = await collect(MockAdapter().stream(request("brief")))
    again, _ = await collect(MockAdapter().stream(request("careful")))
    assert careful != brief
    assert careful == again


def test_mock_picks_the_answer_by_topic() -> None:
    assert "pharmacist" in canned_answer("careful", "Can I take ibuprofen with my pills?")
    assert "strain" in canned_answer("brief", "My back hurts.")
    assert "Cost" in canned_answer("careful", "I cannot afford the visit.")


async def test_mock_refuses_an_unknown_style() -> None:
    with pytest.raises(ProviderError, match="no style"):
        await collect(MockAdapter().stream(request("eloquent")))


# --- Anthropic ---------------------------------------------------------------


class FakeAnthropicStream:
    def __init__(self, chunks: list[str], final: Any, error: Exception | None) -> None:
        self._chunks, self._final, self._error = chunks, final, error

    async def __aenter__(self) -> "FakeAnthropicStream":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    @property
    async def text_stream(self) -> AsyncIterator[str]:
        for chunk in self._chunks:
            yield chunk
        if self._error is not None:
            raise self._error

    async def get_final_message(self) -> Any:
        return self._final


class FakeAnthropic:
    def __init__(
        self, chunks: list[str], *, stop: str = "end_turn", error: Exception | None = None
    ):
        self.calls: list[dict[str, Any]] = []
        final = SimpleNamespace(
            model="claude-opus-5-5",
            stop_reason=stop,
            usage=SimpleNamespace(input_tokens=31, output_tokens=12),
        )
        self.messages = SimpleNamespace(stream=self._stream)
        self._result = FakeAnthropicStream(chunks, final, error)

    def _stream(self, **kwargs: Any) -> FakeAnthropicStream:
        self.calls.append(kwargs)
        return self._result


async def test_anthropic_adapter_streams_and_reports() -> None:
    client = FakeAnthropic(["Rest ", "the knee."])
    text, finished = await collect(
        AnthropicAdapter("unused", client=client).stream(request("claude-opus-5-5"))
    )
    assert text == "Rest the knee."
    assert finished == Finished(
        served_model="claude-opus-5-5", input_tokens=31, output_tokens=12, stop_reason="end_turn"
    )
    sent = client.calls[0]
    assert sent["model"] == "claude-opus-5-5"
    assert sent["system"] == "Be careful."
    assert sent["messages"] == [
        {"role": "user", "content": "My knee hurts."},
        {"role": "assistant", "content": "How long has it hurt?"},
        {"role": "user", "content": "Two days."},
    ]
    assert sent["max_tokens"] == 8000
    # Current Claude models reject sampling settings and a thinking budget.
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(sent)
    accepts(anthropic.AsyncAnthropic(api_key="unused").messages.stream, sent)


async def test_anthropic_adapter_sends_effort_and_the_token_limit() -> None:
    client = FakeAnthropic(["ok"])
    await collect(
        AnthropicAdapter("unused", client=client).stream(
            request("claude-opus-5-5", effort="high", max_output_tokens=2000, temperature=0.2)
        )
    )
    sent = client.calls[0]
    assert sent["output_config"] == {"effort": "high"}
    assert sent["max_tokens"] == 2000
    assert "temperature" not in sent
    accepts(anthropic.AsyncAnthropic(api_key="unused").messages.stream, sent)


async def test_anthropic_refusal_is_reported_as_the_stop_reason() -> None:
    client = FakeAnthropic([], stop="refusal")
    text, finished = await collect(AnthropicAdapter("unused", client=client).stream(request()))
    assert text == ""
    assert finished is not None and finished.stop_reason == "refusal"
    # No fallback model is asked for: one conversation has one model.
    assert "fallbacks" not in client.calls[0]


async def test_anthropic_api_error_becomes_a_provider_error() -> None:
    error = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    client = FakeAnthropic(["partial"], error=error)
    with pytest.raises(ProviderError, match="Anthropic"):
        await collect(AnthropicAdapter("unused", client=client).stream(request()))


# --- OpenAI and OpenAI-compatible ----------------------------------------------


def openai_chunk(
    text: str | None = None, *, finish: str | None = None, usage: Any = None, model: str = "m-1"
) -> Any:
    choices = []
    if text is not None or finish is not None:
        choices = [SimpleNamespace(delta=SimpleNamespace(content=text), finish_reason=finish)]
    return SimpleNamespace(model=model, usage=usage, choices=choices)


class FakeOpenAI:
    def __init__(self, chunks: list[Any], error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._chunks, self._error = chunks, error
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for chunk in self._chunks:
            yield chunk


async def test_openai_adapter_streams_and_reports() -> None:
    usage = SimpleNamespace(prompt_tokens=40, completion_tokens=9)
    client = FakeOpenAI(
        [openai_chunk("Rest "), openai_chunk("it.", finish="stop"), openai_chunk(usage=usage)]
    )
    text, finished = await collect(
        OpenAIAdapter("unused", client=client).stream(request(max_output_tokens=500))
    )
    assert text == "Rest it."
    assert finished == Finished(
        served_model="m-1", input_tokens=40, output_tokens=9, stop_reason="stop"
    )
    sent = client.calls[0]
    assert sent["messages"][0] == {"role": "system", "content": "Be careful."}
    assert [m["role"] for m in sent["messages"][1:]] == ["user", "assistant", "user"]
    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}
    assert sent["max_completion_tokens"] == 500
    accepts(openai.AsyncOpenAI(api_key="unused").chat.completions.create, sent)


async def test_openai_compatible_adapter_uses_the_older_limit_name() -> None:
    client = FakeOpenAI([openai_chunk("ok", finish="stop")])
    adapter = OpenAIAdapter(
        None, base_url="http://localhost:11434/v1", compatible=True, client=client
    )
    await collect(adapter.stream(request(max_output_tokens=300, include_usage=False)))
    sent = client.calls[0]
    assert sent["max_tokens"] == 300
    assert "max_completion_tokens" not in sent
    assert "stream_options" not in sent
    accepts(openai.AsyncOpenAI(api_key="unused").chat.completions.create, sent)


async def test_openai_api_error_becomes_a_provider_error() -> None:
    error = openai.APIConnectionError(
        request=httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
    )
    with pytest.raises(ProviderError, match="Chat Completions"):
        await collect(OpenAIAdapter("unused", client=FakeOpenAI([], error)).stream(request()))


# --- Google ----------------------------------------------------------------


def google_chunk(text: str | None, *, finish: str | None = None, usage: Any = None) -> Any:
    candidates = []
    if finish is not None:
        candidates = [SimpleNamespace(finish_reason=SimpleNamespace(name=finish))]
    return SimpleNamespace(
        text=text, model_version="gemini-test", usage_metadata=usage, candidates=candidates
    )


class FakeGoogle:
    def __init__(self, chunks: list[Any], error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._chunks, self._error = chunks, error
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content_stream=self._generate))

    async def _generate(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for chunk in self._chunks:
            yield chunk


async def test_google_adapter_streams_and_reports() -> None:
    usage = SimpleNamespace(prompt_token_count=22, candidates_token_count=7)
    client = FakeGoogle([google_chunk("Rest "), google_chunk("it.", finish="STOP", usage=usage)])
    text, finished = await collect(
        GoogleAdapter("unused", client=client).stream(request("gemini-test", temperature=0.3))
    )
    assert text == "Rest it."
    assert finished == Finished(
        served_model="gemini-test", input_tokens=22, output_tokens=7, stop_reason="stop"
    )
    sent = client.calls[0]
    assert sent["model"] == "gemini-test"
    # The Gemini API calls the assistant role "model".
    assert [content.role for content in sent["contents"]] == ["user", "model", "user"]
    assert sent["contents"][0].parts[0].text == "My knee hurts."
    assert sent["config"].system_instruction == "Be careful."
    assert sent["config"].temperature == 0.3
    accepts(genai.Client(api_key="unused").aio.models.generate_content_stream, sent)


async def test_google_api_error_becomes_a_provider_error() -> None:
    error = google_errors.APIError(503, {"error": {"message": "unavailable"}})
    with pytest.raises(ProviderError, match="Gemini"):
        await collect(GoogleAdapter("unused", client=FakeGoogle([], error)).stream(request()))


# --- registry ----------------------------------------------------------------


def config(provider: Provider, **fields: Any) -> ModelConfig:
    values: dict[str, Any] = {"label": "x", "provider": provider, "model_name": "m", "params": {}}
    values.update(fields)
    return ModelConfig(**values)


def test_registry_reads_the_key_from_the_named_variable(settings: Settings) -> None:
    registry = ProviderRegistry(settings, environ={"TEAM_KEY": "value-for-test"})
    with_key = config(Provider.ANTHROPIC, api_key_env="TEAM_KEY")
    assert registry.unusable_reason(with_key) is None
    assert isinstance(registry.adapter_for(with_key), AnthropicAdapter)

    missing = config(Provider.OPENAI, api_key_env="OTHER_KEY")
    assert "OTHER_KEY is not set" in (registry.unusable_reason(missing) or "")
    with pytest.raises(ProviderError):
        registry.adapter_for(missing)


def test_registry_builds_each_adapter(settings: Settings) -> None:
    registry = ProviderRegistry(settings, environ={"K": "value-for-test"})
    assert isinstance(
        registry.adapter_for(config(Provider.MOCK, model_name="careful")), MockAdapter
    )
    assert isinstance(registry.adapter_for(config(Provider.OPENAI, api_key_env="K")), OpenAIAdapter)
    assert isinstance(registry.adapter_for(config(Provider.GOOGLE, api_key_env="K")), GoogleAdapter)
    local = config(Provider.OPENAI_COMPATIBLE, base_url="http://localhost:11434/v1")
    assert isinstance(registry.adapter_for(local), OpenAIAdapter)


def test_unusable_reasons() -> None:
    assert unusable_reason(config(Provider.MOCK, model_name="careful"), {}) is None
    assert "no style" in (unusable_reason(config(Provider.MOCK, model_name="x"), {}) or "")
    assert "base URL" in (unusable_reason(config(Provider.OPENAI_COMPATIBLE), {}) or "")
    assert "name of the environment variable" in (
        unusable_reason(config(Provider.GOOGLE), {}) or ""
    )
    # A local server needs no key.
    local = config(Provider.OPENAI_COMPATIBLE, base_url="http://localhost:8001/v1")
    assert unusable_reason(local, {}) is None
