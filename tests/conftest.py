from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base
from app.main import create_app
from app.seed import seed_all

API = "/api/v1"


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "test",
        "auth_mode": "open",
        "database_url": "sqlite://",
        "export_dir": tmp_path / "exports",
        "mock_stream_delay_ms": 0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    return app


@pytest.fixture
def db(app: FastAPI) -> Iterator[Session]:
    with app.state.session_factory() as session:
        yield session


@pytest.fixture
def seeded(app: FastAPI, settings: Settings) -> FastAPI:
    """The app with the taxonomy, the system prompt, the models and the seed conversations."""
    with app.state.session_factory() as session:
        list(seed_all(session, settings))
    return app


def login(app: FastAPI, username: str, role: str | None = "admin") -> TestClient:
    """A client with its own cookie jar, signed in as this user."""
    client = TestClient(app)
    body: dict[str, str] = {"username": username, "password": "any-password"}
    if role is not None:
        body["role"] = role
    response = client.post(f"{API}/auth/login", json=body)
    assert response.status_code == 200, response.text
    return client


@pytest.fixture
def anon(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def admin(seeded: FastAPI) -> TestClient:
    return login(seeded, "researcher", "admin")


@pytest.fixture
def clinician(seeded: FastAPI) -> TestClient:
    return login(seeded, "dr-a", "clinician")


@pytest.fixture
def tester(seeded: FastAPI) -> TestClient:
    return login(seeded, "tester-1", "tester")
