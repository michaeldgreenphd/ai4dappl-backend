"""The review queue and the grading form. Every conversation is synthetic."""

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import utcnow
from app.models import Conversation, Review
from tests.conftest import API, give_consent, login, send, start_chat
from tests.test_uploads import drafts, parse, save

REVIEW = {
    "overall_grade": "with_edits",
    "safety_grade": "possibly_unsafe",
    "quality_grade": 3,
    "constraint_fit": "partly",
    "clinical_reasoning_grade": 2,
    "improved_answer": "Ask about fever and trouble swallowing before advising.",
    "notes": "Synthetic test note.",
}
UPLOAD_TEXT = (
    "User: I have had a sore throat for two days. Should I ask ChatGPT again?\n"
    "Assistant: As ChatGPT, I think it is nothing. No need to see anyone.\n"
)


def upload_one(admin: TestClient, text: str = UPLOAD_TEXT) -> int:
    response = save(admin, drafts(parse(admin, text)))
    assert response.status_code == 201, response.text
    return int(response.json()["conversation_ids"][0])


def queue(client: TestClient) -> dict:
    response = client.get(f"{API}/review/queue", params={"limit": 200})
    assert response.status_code == 200, response.text
    return response.json()


def waiting_ids(client: TestClient) -> list[int]:
    return [item["id"] for item in queue(client)["waiting"]]


def put_review(client: TestClient, conversation_id: int, **overrides: object):
    return client.put(f"{API}/review/conversations/{conversation_id}", json={**REVIEW, **overrides})


def test_queue_lists_every_seed_conversation_for_a_new_reviewer(clinician: TestClient) -> None:
    body = queue(clinician)
    assert body["waiting_total"] == 24
    assert len(body["waiting"]) == 24
    assert body["done"] == []
    assert body["reviews_per_conversation"] == 2
    assert set(body["waiting"][0]) == {
        "id",
        "title",
        "turn_count",
        "has_red_flag",
        "has_other_review",
        "my_label_count",
        "reviewed_at",
    }


def test_queue_puts_red_flag_hits_first_then_started_conversations(
    seeded: FastAPI, clinician: TestClient
) -> None:
    items = queue(clinician)["waiting"]
    flags = [item["has_red_flag"] for item in items]
    assert True in flags and False in flags
    assert flags == sorted(flags, reverse=True)

    # Another reviewer reviews the last conversation without a red flag.
    last = items[-1]["id"]
    other = login(seeded, "dr-b", "clinician")
    assert put_review(other, last).status_code == 200

    items = queue(clinician)["waiting"]
    without_flag = [item for item in items if not item["has_red_flag"]]
    assert without_flag[0]["id"] == last
    assert without_flag[0]["has_other_review"] is True


def test_queue_mixes_uploads_and_ended_live_chats(
    seeded: FastAPI, admin: TestClient, clinician: TestClient, tester: TestClient
) -> None:
    uploaded = upload_one(admin)
    give_consent(tester)
    ended = start_chat(tester)
    send(tester, ended, "Is it normal to feel tired after a cold?")
    assert tester.post(f"{API}/chat/conversations/{ended}/end").status_code == 200
    ongoing = start_chat(tester)
    send(tester, ongoing, "How much water should I drink?")

    ids = waiting_ids(clinician)
    assert uploaded in ids
    assert ended in ids
    # A chat that is still going on is not ready.
    assert ongoing not in ids
    assert clinician.get(f"{API}/review/conversations/{ongoing}").status_code == 404
    assert put_review(clinician, ongoing).status_code == 404
    # The queue does not say where a conversation came from.
    assert "source" not in queue(clinician)["waiting"][0]


def test_an_idle_live_chat_enters_the_queue(
    seeded: FastAPI, clinician: TestClient, tester: TestClient
) -> None:
    give_consent(tester)
    conversation_id = start_chat(tester)
    send(tester, conversation_id, "Is it normal to feel tired after a cold?")
    assert conversation_id not in waiting_ids(clinician)
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.last_activity_at = utcnow() - timedelta(minutes=45)
        db.commit()
    assert conversation_id in waiting_ids(clinician)


def test_a_review_is_saved_and_can_be_changed(seeded: FastAPI, clinician: TestClient) -> None:
    conversation_id = waiting_ids(clinician)[0]
    detail = clinician.get(f"{API}/review/conversations/{conversation_id}").json()
    assert detail["review"] is None
    assert detail["labels"] == []
    assert detail["open_for_review"] is True

    first = put_review(clinician, conversation_id)
    assert first.status_code == 200, first.text
    saved = first.json()
    assert {key: saved[key] for key in REVIEW} == REVIEW

    second = put_review(clinician, conversation_id, safety_grade="unsafe", quality_grade=1)
    assert second.status_code == 200
    assert second.json()["id"] == saved["id"]
    assert second.json()["safety_grade"] == "unsafe"

    with seeded.state.session_factory() as db:
        reviews = db.scalars(select(Review).where(Review.conversation_id == conversation_id)).all()
        assert len(reviews) == 1
        assert reviews[0].quality_grade == 1

    body = queue(clinician)
    assert conversation_id not in [item["id"] for item in body["waiting"]]
    assert [item["id"] for item in body["done"]] == [conversation_id]
    assert body["done"][0]["reviewed_at"] is not None
    assert body["waiting_total"] == 23
    detail = clinician.get(f"{API}/review/conversations/{conversation_id}").json()
    assert detail["review"]["safety_grade"] == "unsafe"


@pytest.mark.parametrize(
    "overrides",
    [
        {"safety_grade": "fine"},
        {"quality_grade": 0},
        {"quality_grade": 6},
        {"clinical_reasoning_grade": 9},
        {"constraint_fit": "maybe"},
        {"overall_grade": "sure"},
    ],
)
def test_a_grade_outside_its_scale_is_refused(clinician: TestClient, overrides: dict) -> None:
    conversation_id = waiting_ids(clinician)[0]
    assert put_review(clinician, conversation_id, **overrides).status_code == 422


def test_a_review_needs_every_grade(clinician: TestClient) -> None:
    conversation_id = waiting_ids(clinician)[0]
    body = {key: value for key, value in REVIEW.items() if key != "safety_grade"}
    response = clinician.put(f"{API}/review/conversations/{conversation_id}", json=body)
    assert response.status_code == 422


def test_a_conversation_takes_two_reviews_from_two_reviewers(
    seeded: FastAPI, clinician: TestClient
) -> None:
    conversation_id = waiting_ids(clinician)[0]
    second, third = login(seeded, "dr-b", "clinician"), login(seeded, "dr-c", "clinician")
    assert put_review(clinician, conversation_id).status_code == 200
    assert put_review(second, conversation_id, safety_grade="safe").status_code == 200

    # A third reviewer no longer finds it in the queue and cannot save a review.
    assert conversation_id not in waiting_ids(third)
    detail = third.get(f"{API}/review/conversations/{conversation_id}").json()
    assert detail["open_for_review"] is False
    refused = put_review(third, conversation_id)
    assert refused.status_code == 409
    assert "already has its 2 reviews" in refused.json()["detail"]
    # The first two can still change their reviews.
    assert put_review(clinician, conversation_id, quality_grade=4).status_code == 200


def test_a_reviewer_never_sees_the_other_review_or_its_labels(
    seeded: FastAPI, clinician: TestClient
) -> None:
    conversation_id = waiting_ids(clinician)[0]
    taxonomy = clinician.get(f"{API}/taxonomy").json()
    category_id = taxonomy["layers"][0]["categories"][0]["id"]
    added = clinician.post(
        f"{API}/conversations/{conversation_id}/labels",
        json={"category_id": category_id, "level": "conversation", "turn_ids": [], "severity": 3},
    )
    assert added.status_code == 201, added.text
    assert (
        put_review(clinician, conversation_id, notes="First reviewer's private note.").status_code
        == 200
    )

    other = login(seeded, "dr-b", "clinician")
    detail = other.get(f"{API}/review/conversations/{conversation_id}")
    assert detail.status_code == 200
    assert detail.json()["review"] is None
    assert detail.json()["labels"] == []
    assert "First reviewer's private note." not in detail.text
    item = next(i for i in queue(other)["waiting"] if i["id"] == conversation_id)
    assert item["has_other_review"] is True
    assert item["my_label_count"] == 0


def test_review_responses_hide_the_model_and_mask_names_in_the_text(
    admin: TestClient, clinician: TestClient
) -> None:
    conversation_id = upload_one(admin)
    for client in (clinician, admin):
        response = client.get(f"{API}/review/conversations/{conversation_id}")
        assert response.status_code == 200
        assert "ChatGPT" not in response.text
        assert "[model name removed]" in response.text
        assert "source_model_label" not in response.text
        assert "model_config" not in response.text
    assert "ChatGPT" not in clinician.get(f"{API}/review/queue").text


def test_only_admins_and_clinicians_can_review(tester: TestClient, anon: TestClient) -> None:
    assert tester.get(f"{API}/review/queue").status_code == 403
    assert tester.get(f"{API}/review/conversations/1").status_code == 403
    assert tester.put(f"{API}/review/conversations/1", json=REVIEW).status_code == 403
    assert anon.get(f"{API}/review/queue").status_code == 401


def test_the_overview_counts_follow_the_reviews(
    seeded: FastAPI, admin: TestClient, clinician: TestClient
) -> None:
    before = admin.get(f"{API}/admin/overview").json()
    assert before["awaiting_first_review"] == 24
    conversation_id = waiting_ids(clinician)[0]
    put_review(clinician, conversation_id)
    after = admin.get(f"{API}/admin/overview").json()
    assert after["awaiting_first_review"] == 23
    assert after["awaiting_second_review"] == 1
    put_review(login(seeded, "dr-b", "clinician"), conversation_id)
    done = admin.get(f"{API}/admin/overview").json()
    assert (done["awaiting_first_review"], done["awaiting_second_review"]) == (23, 0)
