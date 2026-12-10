import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Base
from app.main import create_app
from app.models import ModelConfig
from app.providers.base import ChatRequest, ProviderAdapter, StreamEvent
from app.providers.registry import ProviderRegistry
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


# --- chat helpers ------------------------------------------------------------


def give_consent(client: TestClient, *, research: bool = True, training: bool = False) -> None:
    version = client.get(f"{API}/consent/current").json()["document"]["version"]
    response = client.post(
        f"{API}/consent",
        json={"version": version, "allow_research_use": research, "allow_training_use": training},
    )
    assert response.status_code == 200, response.text


def start_chat(client: TestClient) -> int:
    response = client.post(f"{API}/chat/conversations")
    assert response.status_code == 201, response.text
    conversation_id: int = response.json()["id"]
    return conversation_id


def sse_events(text: str) -> list[dict[str, Any]]:
    """Parse the body of an event stream. Comment lines (keep-alives) are skipped."""
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        data = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if data:
            events.append(json.loads("\n".join(data)))
    return events


def send(client: TestClient, conversation_id: int, text: str) -> list[dict[str, Any]]:
    response = client.post(
        f"{API}/chat/conversations/{conversation_id}/messages", json={"text": text}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return sse_events(response.text)


class ScriptedAdapter:
    """An adapter that replays a list of stream events, and records each request.
    An exception in the list is raised at that point."""

    def __init__(self, script: list[StreamEvent | Exception]) -> None:
        self.script = script
        self.requests: list[ChatRequest] = []

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(request)
        for item in self.script:
            if isinstance(item, Exception):
                raise item
            yield item


class FixedRegistry(ProviderRegistry):
    """Hands out one adapter for every model, so that a test controls the answer."""

    def __init__(self, settings: Settings, adapter: ProviderAdapter) -> None:
        super().__init__(settings, environ={})
        self._adapter = adapter

    def unusable_reason(self, config: ModelConfig) -> str | None:
        return None

    def adapter_for(self, config: ModelConfig) -> ProviderAdapter:
        return self._adapter
