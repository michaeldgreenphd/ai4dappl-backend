"""Model rotation: weighted random choice per new conversation, logged."""

import random
from collections import Counter

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.chat.rotation import NoActiveModelError, choose_model, rotation_candidates
from app.enums import Provider
from app.models import Conversation, ModelConfig, RotationAssignment, Turn
from tests.conftest import API, give_consent, login, send, start_chat


def add_models(db: Session, *specs: tuple[str, float, bool]) -> dict[str, ModelConfig]:
    models = {}
    for label, weight, active in specs:
        model = ModelConfig(
            label=label,
            provider=Provider.MOCK,
            model_name="careful",
            weight=weight,
            is_active=active,
            params={},
        )
        db.add(model)
        models[label] = model
    db.commit()
    return models


def test_draws_follow_the_weights(db: Session) -> None:
    add_models(db, ("heavy", 3.0, True), ("light", 1.0, True))
    rng = random.Random(20260110)
    draws = Counter(choose_model(db, rng)[0].label for _ in range(4000))
    # Expected share of "heavy" is 0.75. With 4000 draws the standard error is
    # about 0.007, so 0.03 is more than four standard errors.
    assert draws["heavy"] / 4000 == pytest.approx(0.75, abs=0.03)
    assert draws["heavy"] + draws["light"] == 4000


def test_inactive_zero_weight_and_unusable_models_are_never_drawn(db: Session) -> None:
    models = add_models(
        db, ("on", 1.0, True), ("off", 5.0, False), ("zero", 0.0, True), ("no-key", 5.0, True)
    )
    rng = random.Random(1)

    def usable(config: ModelConfig) -> bool:
        return config.id != models["no-key"].id

    assert [m.label for m in rotation_candidates(db, usable)] == ["on"]
    assert {choose_model(db, rng, usable)[0].label for _ in range(200)} == {"on"}


def test_no_active_model_is_an_error(db: Session) -> None:
    add_models(db, ("off", 1.0, False))
    with pytest.raises(NoActiveModelError):
        choose_model(db, random.Random(1))


def test_each_new_chat_gets_one_model_and_the_draw_is_logged(seeded: FastAPI) -> None:
    seeded.state.rng = random.Random(7)
    client = login(seeded, "tester-rot", "tester")
    give_consent(client)
    ids = [start_chat(client) for _ in range(12)]

    with seeded.state.session_factory() as db:
        active = {m.id for m in db.scalars(select(ModelConfig).where(ModelConfig.is_active)).all()}
        assert len(active) == 2
        assigned = set()
        for conversation_id in ids:
            conversation = db.get(Conversation, conversation_id)
            assert conversation is not None
            assert conversation.model_config_id in active
            assigned.add(conversation.model_config_id)
            log = db.scalar(
                select(RotationAssignment).where(
                    RotationAssignment.conversation_id == conversation_id
                )
            )
            assert log is not None
            assert log.model_config_id == conversation.model_config_id
            assert {c["model_config_id"] for c in log.candidates} == active
            assert all(c["weight"] == 1.0 for c in log.candidates)
        # Twelve draws from two equal weights: both models appear.
        assert assigned == active


def test_a_conversation_keeps_its_model_when_the_weights_change(
    seeded: FastAPI, admin: TestClient
) -> None:
    client = login(seeded, "tester-keep", "tester")
    give_consent(client)
    conversation_id = start_chat(client)
    send(client, conversation_id, "My knee hurts.")

    with seeded.state.session_factory() as db:
        first_model = db.get(Conversation, conversation_id).model_config_id  # type: ignore[union-attr]
    # Switch the conversation's model off. The chat goes on with the same model.
    response = admin.patch(f"{API}/admin/models/{first_model}", json={"is_active": False})
    assert response.status_code == 200, response.text
    events = send(client, conversation_id, "It is swollen now.")
    assert events[-1]["type"] == "done"

    with seeded.state.session_factory() as db:
        answers = db.scalars(
            select(Turn).where(Turn.conversation_id == conversation_id, Turn.role == "assistant")
        ).all()
        assert [turn.model_config_id for turn in answers] == [first_model, first_model]


def test_chat_is_unavailable_without_an_active_model(seeded: FastAPI, admin: TestClient) -> None:
    for model in admin.get(f"{API}/admin/models").json():
        admin.patch(f"{API}/admin/models/{model['id']}", json={"is_active": False})
    client = login(seeded, "tester-none", "tester")
    give_consent(client)
    response = client.post(f"{API}/chat/conversations")
    assert response.status_code == 503
    assert "not available" in response.json()["detail"]
    with seeded.state.session_factory() as db:
        assert db.scalar(select(Conversation).where(Conversation.source == "live_chat")) is None
