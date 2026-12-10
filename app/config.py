"""Settings read from environment variables, and the startup guard."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent

SUPPORTED_AUTH_MODES = ("open",)


class StartupRefusedError(RuntimeError):
    """The settings describe a configuration that the app must not run in."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    # "open" is the demo login: any non-empty username and password signs in.
    auth_mode: str = "open"
    database_url: str = f"sqlite:///{REPO_ROOT / 'var' / 'afp.db'}"

    session_cookie_name: str = "afp_session"
    session_ttl_hours: int = 12

    # Bearer token for the read-only export route. The route answers 503 when unset.
    export_api_token: str | None = None
    export_dir: Path = REPO_ROOT / "var" / "exports"

    # A live chat closes after this many minutes without a message.
    chat_idle_close_minutes: int = 30
    reviews_per_conversation: int = 2

    taxonomy_dir: Path = REPO_ROOT / "taxonomy"
    safety_dir: Path = REPO_ROOT / "safety"
    consent_dir: Path = REPO_ROOT / "consent"
    seed_dir: Path = REPO_ROOT / "seed"

    # Pause between chunks of a mock answer, so that streaming is visible in the browser.
    mock_stream_delay_ms: int = 20
    # Upper bound on the text of one upload or one chat message, in characters.
    max_upload_chars: int = 400_000
    max_message_chars: int = 8_000
    # A live chat takes no further message after this many turns. This bounds the cost
    # of one conversation on a live model.
    max_chat_turns: int = 60

    @property
    def open_login(self) -> bool:
        return self.auth_mode == "open"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


def check_startup(settings: Settings) -> None:
    """Refuse configurations that must never run.

    Hard rule: open login must not run in production. Do not add a bypass.
    """
    if settings.auth_mode not in SUPPORTED_AUTH_MODES:
        raise StartupRefusedError(
            f"AUTH_MODE={settings.auth_mode!r} is not supported. "
            f"Supported modes: {', '.join(SUPPORTED_AUTH_MODES)}. "
            "Real accounts are not built yet; see app/auth/provider.py."
        )
    if settings.is_production and settings.open_login:
        raise StartupRefusedError(
            "Refusing to start: AUTH_MODE=open and APP_ENV=production. "
            "Open login lets anyone sign in with any username and password, "
            "so it must not run in production. "
            "Set AUTH_MODE to a real account mode, or set APP_ENV=development for a demo."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
