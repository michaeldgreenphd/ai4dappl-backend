import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import StartupRefusedError, check_startup
from app.main import create_app
from tests.conftest import make_settings

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_production_refuses_open_login(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, app_env="production", auth_mode="open")
    with pytest.raises(StartupRefusedError, match="AUTH_MODE=open and APP_ENV=production"):
        check_startup(settings)
    with pytest.raises(StartupRefusedError):
        create_app(settings)


def test_open_login_is_the_default_and_starts_in_development(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, app_env="development")
    assert settings.auth_mode == "open"
    create_app(settings)


def test_production_with_default_auth_mode_refuses(tmp_path: Path) -> None:
    """Leaving AUTH_MODE unset in production must not start an open login."""
    from app.config import Settings

    settings = Settings(_env_file=None, app_env="production", database_url="sqlite://")  # type: ignore[call-arg]
    with pytest.raises(StartupRefusedError):
        create_app(settings)


def test_unknown_auth_mode_refuses(tmp_path: Path) -> None:
    with pytest.raises(StartupRefusedError, match="not supported"):
        check_startup(make_settings(tmp_path, auth_mode="accounts"))


def test_serve_command_prints_the_reason_and_exits(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "APP_ENV": "production",
        "AUTH_MODE": "open",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}",
    }
    result = subprocess.run(
        [sys.executable, "-m", "app", "serve", "--port", "8099"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert "Refusing to start" in result.stderr
    assert "Traceback" not in result.stderr
