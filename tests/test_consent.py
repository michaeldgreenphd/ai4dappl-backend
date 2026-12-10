"""Consent is enforced by the backend: no chat without a recorded consent for
the current consent version that allows research use."""

import shutil
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.chat.consent import load_consent_document
from app.db import Base
from app.main import create_app
from app.models import Consent, Conversation
from app.seed import seed_all
from tests.conftest import API, give_consent, login, make_settings, send, start_chat


def test_consent_text_and_status(tester: TestClient) -> None:
    status = tester.get(f"{API}/consent/current").json()
    assert status["can_chat"] is False
    assert status["recorded"] is None
    document = status["document"]
    assert document["version"] == "1.0"
    assert "research tool, not a clinical service" in document["intro"]
    assert len(document["sections"]) >= 4
    assert "required" in document["research_use_statement"]
    assert "optional" in document["training_use_statement"]


def test_consent_routes_need_a_login(anon: TestClient) -> None:
    assert anon.get(f"{API}/consent/current").status_code == 401
    assert anon.post(f"{API}/chat/conversations").status_code == 401


def test_chat_is_refused_without_consent(tester: TestClient) -> None:
    response = tester.post(f"{API}/chat/conversations")
    assert response.status_code == 403
    assert "consent" in response.json()["detail"]


def test_chat_is_refused_when_research_use_is_not_allowed(tester: TestClient) -> None:
    give_consent(tester, research=False, training=True)
    status = tester.get(f"{API}/consent/current").json()
    assert status["can_chat"] is False
    # Training use cannot be recorded without research use.
    assert status["recorded"] == {
        "version": "1.0",
        "allow_research_use": False,
        "allow_training_use": False,
        "created_at": status["recorded"]["created_at"],
    }
    assert tester.post(f"{API}/chat/conversations").status_code == 403


def test_chat_starts_after_consent_and_the_conversation_records_it(
    seeded: FastAPI, tester: TestClient
) -> None:
    give_consent(tester, research=True, training=True)
    conversation_id = start_chat(tester)
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None and conversation.consent is not None
        assert conversation.consent.basis == "tester_consent"
        assert conversation.consent.version == "1.0"
        assert conversation.consent.allow_research_use is True
        assert conversation.consent.allow_training_use is True


def test_a_wrong_consent_version_is_refused(tester: TestClient) -> None:
    response = tester.post(
        f"{API}/consent",
        json={"version": "0.9", "allow_research_use": True, "allow_training_use": False},
    )
    assert response.status_code == 409
    assert tester.get(f"{API}/consent/current").json()["can_chat"] is False


def test_withdrawing_consent_stops_a_chat_that_has_started(
    seeded: FastAPI, tester: TestClient
) -> None:
    give_consent(tester)
    conversation_id = start_chat(tester)
    send(tester, conversation_id, "My knee hurts.")

    give_consent(tester, research=False)
    url = f"{API}/chat/conversations/{conversation_id}"
    assert tester.post(f"{url}/messages", json={"text": "Still there?"}).status_code == 403
    assert tester.get(url).status_code == 403
    assert tester.post(f"{API}/chat/conversations").status_code == 403
    # Ending the chat is still possible.
    assert tester.post(f"{url}/end").status_code == 200

    with seeded.state.session_factory() as db:
        # Each answer is its own record. Nothing is overwritten.
        rows = db.scalars(select(Consent).where(Consent.basis == "tester_consent")).all()
        assert [row.allow_research_use for row in rows] == [True, False]
        # The refused message was not stored.
        assert len(db.get(Conversation, conversation_id).turns) == 2  # type: ignore[union-attr]


def test_a_new_consent_version_asks_everyone_again(tmp_path: Path) -> None:
    consent_dir = tmp_path / "consent"
    settings = make_settings(tmp_path)
    shutil.copytree(settings.consent_dir, consent_dir)
    settings = make_settings(tmp_path, consent_dir=consent_dir)
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as db:
        list(seed_all(db, settings))

    client = login(app, "tester-v", "tester")
    give_consent(client)
    conversation_id = start_chat(client)

    # The researchers publish version 1.1 of the text.
    text = (consent_dir / "v1.0.yaml").read_text().replace('version: "1.0"', 'version: "1.1"')
    (consent_dir / "v1.1.yaml").write_text(text)
    load_consent_document.cache_clear()
    try:
        status = client.get(f"{API}/consent/current").json()
        assert status["document"]["version"] == "1.1"
        assert status["recorded"]["version"] == "1.0"
        assert status["can_chat"] is False
        response = client.post(
            f"{API}/chat/conversations/{conversation_id}/messages", json={"text": "Hello"}
        )
        assert response.status_code == 403

        give_consent(client)
        assert client.get(f"{API}/consent/current").json()["can_chat"] is True
        assert send(client, conversation_id, "Hello")[-1]["type"] == "done"
    finally:
        load_consent_document.cache_clear()
