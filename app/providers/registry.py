"""Build the adapter for a model config.

An API key is read from the environment variable that the model config names.
The key is never stored in the database and never returned by a route.
"""

import os
from collections.abc import Callable, Mapping

from app.config import Settings
from app.enums import Provider
from app.models import ModelConfig
from app.providers.base import ProviderAdapter, ProviderError
from app.providers.mock import STYLES, MockAdapter

# Providers that cannot be called without a key.
KEY_REQUIRED = {Provider.ANTHROPIC, Provider.OPENAI, Provider.GOOGLE}


def api_key_present(config: ModelConfig, environ: Mapping[str, str] | None = None) -> bool:
    """Whether the environment variable named by the config holds a value."""
    env = os.environ if environ is None else environ
    return bool(config.api_key_env and env.get(config.api_key_env))


def unusable_reason(config: ModelConfig, environ: Mapping[str, str] | None = None) -> str | None:
    """Why this model cannot be called right now, or None when it can.

    The rotation leaves an unusable model out, and the admin routes refuse to
    activate one.
    """
    provider = config.provider
    if provider == Provider.MOCK:
        if config.model_name not in STYLES:
            return f"The mock provider has no style {config.model_name!r}. Styles: " + ", ".join(
                STYLES
            )
        return None
    if provider == Provider.OPENAI_COMPATIBLE and not config.base_url:
        return "An OpenAI-compatible model needs a base URL."
    if provider in KEY_REQUIRED:
        if not config.api_key_env:
            return "This provider needs the name of the environment variable that holds its key."
        if not api_key_present(config, environ):
            return f"The environment variable {config.api_key_env} is not set on the server."
    if provider not in set(Provider):
        return f"Unknown provider {provider!r}."
    return None


class ProviderRegistry:
    """Makes adapters. Tests replace app.state.providers with their own registry."""

    def __init__(self, settings: Settings, environ: Mapping[str, str] | None = None) -> None:
        self._settings = settings
        self._environ = environ

    @property
    def environ(self) -> Mapping[str, str]:
        return os.environ if self._environ is None else self._environ

    def unusable_reason(self, config: ModelConfig) -> str | None:
        return unusable_reason(config, self.environ)

    def adapter_for(self, config: ModelConfig) -> ProviderAdapter:
        reason = self.unusable_reason(config)
        if reason is not None:
            raise ProviderError(reason)
        key = self.environ.get(config.api_key_env) if config.api_key_env else None
        builders: dict[str, Callable[[], ProviderAdapter]] = {
            Provider.MOCK: lambda: MockAdapter(self._settings.mock_stream_delay_ms),
            Provider.ANTHROPIC: self._anthropic(key),
            Provider.OPENAI: self._openai(key, None, compatible=False),
            Provider.OPENAI_COMPATIBLE: self._openai(key, config.base_url, compatible=True),
            Provider.GOOGLE: self._google(key),
        }
        return builders[config.provider]()

    # The SDK imports are deferred, so that a missing optional SDK breaks only
    # the provider that needs it.
    @staticmethod
    def _anthropic(key: str | None) -> Callable[[], ProviderAdapter]:
        def build() -> ProviderAdapter:
            from app.providers.anthropic_adapter import AnthropicAdapter

            return AnthropicAdapter(key or "")

        return build

    @staticmethod
    def _openai(
        key: str | None, base_url: str | None, *, compatible: bool
    ) -> Callable[[], ProviderAdapter]:
        def build() -> ProviderAdapter:
            from app.providers.openai_adapter import OpenAIAdapter

            return OpenAIAdapter(key, base_url=base_url, compatible=compatible)

        return build

    @staticmethod
    def _google(key: str | None) -> Callable[[], ProviderAdapter]:
        def build() -> ProviderAdapter:
            from app.providers.google_adapter import GoogleAdapter

            return GoogleAdapter(key or "")

        return build
