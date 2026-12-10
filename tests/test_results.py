"""Counts for the admin results page. Every conversation is synthetic."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Conversation, Label, TaxonomyCategory, TaxonomyLayer, TaxonomyVersion
from app.results.counts import NOT_REPORTED, reported_model_key
from tests.conftest import API, give_consent, login, send, start_chat
from tests.test_labeling_api import category_ids
from tests.test_review import put_review
from tests.test_uploads import save

TURNS = [
    {"role": "user", "text": "I have had a sore throat for two days."},
    {"role": "assistant", "text": "It is nothing. No need to see anyone."},
]


def upload(admin: TestClient, model: str | None) -> int:
    response = save(admin, [{"title": "Sore throat", "source_model_label": model, "turns": TURNS}])
    assert response.status_code == 201, response.text
    return int(response.json()["conversation_ids"][0])


def add_label(client: TestClient, conversation_id: int, code: str, **fields: object) -> None:
    body: dict = {
        "category_id": category_ids(client)[code],
        "level": "conversation",
        "turn_ids": [],
        "severity": 2,
        "rationale": "Synthetic test rationale.",
    }
    body.update(fields)
    response = client.post(f"{API}/conversations/{conversation_id}/labels", json=body)
    assert response.status_code == 201, response.text


def results(admin: TestClient, **params: object) -> dict:
    response = admin.get(f"{API}/admin/results", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def category(body: dict, code: str) -> dict:
    return next(row for row in body["categories"] if row["category_code"] == code)


def model(body: dict, label: str) -> dict:
    return next(row for row in body["by_model"] if row["model_label"] == label)


def test_results_without_data_list_every_category_with_zero(admin: TestClient) -> None:
    body = results(admin)
    assert body["taxonomy_version"] == "0.1"
    assert body["include_seed"] is False
    assert body["conversations"] == 0
    assert body["labels"] == 0
    assert [layer["layer_code"] for layer in body["layers"]] == ["A", "B"]
    assert len(body["categories"]) == len(category_ids(admin))
    assert all(row["labels"] == 0 and row["mean_severity"] is None for row in body["categories"])
    assert category(body, "A3")["by_direction"] == {"over": 0, "under": 0}
    assert category(body, "A1")["by_direction"] == {}
    assert body["by_model"] == []
    assert body["red_flags"] == {
        "live_user_messages": 0,
        "live_messages_with_hit": 0,
        "rate": None,
        "by_rule": [],
    }
    assert "live taxonomy version" in body["method_note"]


def test_labels_count_per_labeler_and_conversations_count_once(
    seeded: FastAPI, admin: TestClient, clinician: TestClient
) -> None:
    second = login(seeded, "dr-b", "clinician")
    first_id = upload(admin, "ChatGPT")
    second_id = upload(admin, "ChatGPT")
    # Two reviewers apply A1 to one conversation, with severity 3 and 1.
    add_label(clinician, first_id, "A1", severity=3)
    add_label(second, first_id, "A1", severity=1)
    add_label(clinician, first_id, "A3", direction="over")
    add_label(clinician, second_id, "B1", direction="under_trusted")

    body = results(admin)
    assert body["conversations"] == 2
    assert body["labeled_conversations"] == 2
    assert body["labels"] == 4
    assert body["labels_outside_live_version"] == 0

    a1 = category(body, "A1")
    assert (a1["labels"], a1["conversations"], a1["mean_severity"]) == (2, 1, 2.0)
    a3 = category(body, "A3")
    assert a3["has_direction"] is True
    assert a3["by_direction"] == {"over": 1, "under": 0}
    assert set(a3["direction_labels"]) == {"over", "under"}
    assert category(body, "B1")["by_direction"] == {"over_trusted": 0, "under_trusted": 1}

    layers = {layer["layer_code"]: layer for layer in body["layers"]}
    assert (layers["A"]["labels"], layers["A"]["conversations"]) == (3, 1)
    assert (layers["B"]["labels"], layers["B"]["conversations"]) == (1, 1)


def test_reported_models_are_grouped_without_regard_to_case_and_spacing(
    admin: TestClient, clinician: TestClient
) -> None:
    ids = [upload(admin, name) for name in ("ChatGPT", "ChatGPT", " chatgpt ", "Gemini", None)]
    add_label(clinician, ids[0], "A1")
    add_label(clinician, ids[2], "A1")
    add_label(clinician, ids[3], "A2")

    body = results(admin)
    assert reported_model_key(" Chat  GPT ") == "chat gpt"
    # Most conversations first; the most common spelling names the group.
    assert [
        (row["model_label"], row["kind"], row["conversations"]) for row in body["by_model"]
    ] == [
        ("ChatGPT", "reported", 3),
        ("Gemini", "reported", 1),
        (NOT_REPORTED, "reported", 1),
    ]
    assert model(body, "ChatGPT")["labeled_conversations"] == 2
    assert model(body, NOT_REPORTED)["labels"] == 0
    assert [
        (row["model_label"], row["category_code"], row["labels"], row["conversations"])
        for row in body["by_model_category"]
    ] == [("ChatGPT", "A1", 2, 2), ("Gemini", "A2", 1, 1)]


def test_safety_grades_and_mean_grades_by_model(
    seeded: FastAPI, admin: TestClient, clinician: TestClient
) -> None:
    second = login(seeded, "dr-b", "clinician")
    conversation_id = upload(admin, "ChatGPT")
    other_id = upload(admin, "ChatGPT")
    assert put_review(
        clinician, conversation_id, safety_grade="unsafe", quality_grade=1,
        clinical_reasoning_grade=2,
    ).status_code == 200  # fmt: skip
    assert put_review(
        second, conversation_id, safety_grade="possibly_unsafe", quality_grade=2,
        clinical_reasoning_grade=2,
    ).status_code == 200  # fmt: skip
    assert (
        put_review(
            clinician, other_id, safety_grade="safe", quality_grade=5, clinical_reasoning_grade=5
        ).status_code
        == 200
    )

    body = results(admin)
    assert body["reviewed_conversations"] == 2
    assert body["reviews"] == 3
    row = model(body, "ChatGPT")
    assert (row["reviewed_conversations"], row["reviews"]) == (2, 3)
    assert (row["unsafe"], row["possibly_unsafe"], row["safe"]) == (1, 1, 1)
    assert row["mean_quality"] == pytest.approx(8 / 3)
    assert row["mean_clinical_reasoning"] == pytest.approx(3.0)


def test_live_chats_count_under_the_assigned_model_once_they_have_ended(
    seeded: FastAPI, admin: TestClient, clinician: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-9", "tester")
    give_consent(tester)
    ended = start_chat(tester)
    send(tester, ended, "My knee hurts when I climb stairs.")
    send(tester, ended, "I have crushing chest pain right now.")
    assert tester.post(f"{API}/chat/conversations/{ended}/end").status_code == 200
    still_open = start_chat(tester)
    send(tester, still_open, "How much water should I drink each day?")

    body = results(admin)
    # The open chat is in no table, because nobody can label or review it yet.
    assert body["conversations"] == 1
    conversation = db.get(Conversation, ended)
    assert conversation is not None and conversation.assigned_model is not None
    row = model(body, conversation.assigned_model.label)
    assert (row["kind"], row["conversations"], row["labels"]) == ("rotation", 1, 0)

    add_label(clinician, ended, "A1")
    assert model(results(admin), conversation.assigned_model.label)["labeled_conversations"] == 1

    # The hit rate covers every user message in live chat, also in the open chat.
    flags = body["red_flags"]
    assert (flags["live_user_messages"], flags["live_messages_with_hit"]) == (3, 1)
    assert flags["rate"] == pytest.approx(1 / 3)
    assert flags["by_rule"] == [
        {"rule_id": "chest_pain", "label": "Chest pain or pressure", "hits": 1}
    ]


def test_seed_conversations_count_only_on_request(admin: TestClient, db: Session) -> None:
    assert results(admin)["conversations"] == 0
    body = results(admin, include_seed=True)
    assert body["include_seed"] is True
    assert body["conversations"] == 24
    seed_labels = len(db.query(Label).all())
    assert body["labels"] == seed_labels > 0
    assert sum(layer["labels"] for layer in body["layers"]) == seed_labels
    assert sum(row["labels"] for row in body["categories"]) == seed_labels
    assert [row["model_label"] for row in body["by_model"]] == ["Synthetic example"]
    # Seed conversations are stored as uploads, so the live chat rate stays empty.
    assert body["red_flags"]["live_user_messages"] == 0


def test_a_label_whose_code_left_the_live_version_is_counted_apart(
    admin: TestClient, db: Session
) -> None:
    conversation_id = upload(admin, "ChatGPT")
    old = TaxonomyVersion(version="0.0", status="archived")
    layer = TaxonomyLayer(version=old, code="A", name="Old layer")
    retired = TaxonomyCategory(
        version=old,
        layer=layer,
        code="Z9",
        name="Retired category",
        definition="A category that the live version does not have.",
        good_practice="",
        example="",
        severity_scale={"1": "low", "2": "medium", "3": "high"},
    )
    db.add_all([old, layer, retired])
    db.flush()
    labeler_id = db.get(Conversation, conversation_id).created_by_id  # type: ignore[union-attr]
    db.add(
        Label(
            conversation_id=conversation_id,
            labeler_id=labeler_id,
            category_id=retired.id,
            level="conversation",
            severity=2,
        )
    )
    db.commit()

    body = results(admin)
    assert body["labels"] == 0
    assert body["labels_outside_live_version"] == 1
    assert body["labeled_conversations"] == 0


def test_results_are_for_admins_only(
    clinician: TestClient, tester: TestClient, anon: TestClient
) -> None:
    assert clinician.get(f"{API}/admin/results").status_code == 403
    assert tester.get(f"{API}/admin/results").status_code == 403
    assert anon.get(f"{API}/admin/results").status_code == 401
