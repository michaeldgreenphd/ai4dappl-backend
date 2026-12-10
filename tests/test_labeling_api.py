from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conversation, Label
from tests.conftest import API


def category_ids(client: TestClient) -> dict[str, int]:
    taxonomy = client.get(f"{API}/taxonomy").json()
    return {
        category["code"]: category["id"]
        for layer in taxonomy["layers"]
        for category in layer["categories"]
    }


def a_conversation(client: TestClient, min_turns: int = 4) -> dict:
    items = client.get(f"{API}/conversations").json()["items"]
    chosen = next(item for item in items if item["turn_count"] >= min_turns)
    return client.get(f"{API}/conversations/{chosen['id']}").json()


def label_body(detail: dict, category_id: int, **overrides: object) -> dict:
    body: dict = {
        "category_id": category_id,
        "level": "turn",
        "turn_ids": [detail["conversation"]["turns"][1]["id"]],
        "severity": 2,
        "rationale": "Synthetic test rationale.",
    }
    body.update(overrides)
    return body


def test_list_shows_seed_conversations_newest_first(clinician: TestClient) -> None:
    body = clinician.get(f"{API}/conversations").json()
    assert body["total"] == 24
    assert len(body["items"]) == 24
    first = body["items"][0]
    assert set(first) == {
        "id",
        "title",
        "source",
        "created_at",
        "turn_count",
        "has_red_flag",
        "my_label_count",
        "my_review_done",
    }
    assert first["my_label_count"] == 0  # the seed author's labels are not this user's


def test_list_paging_and_labeled_filter(clinician: TestClient) -> None:
    page = clinician.get(f"{API}/conversations", params={"limit": 5, "offset": 20}).json()
    assert page["total"] == 24
    assert len(page["items"]) == 4

    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    conversation_id = detail["conversation"]["id"]
    response = clinician.post(
        f"{API}/conversations/{conversation_id}/labels", json=label_body(detail, ids["A2"])
    )
    assert response.status_code == 201, response.text

    mine = clinician.get(f"{API}/conversations", params={"labeled": "by_me"}).json()
    assert [item["id"] for item in mine["items"]] == [conversation_id]
    assert mine["items"][0]["my_label_count"] == 1
    not_mine = clinician.get(f"{API}/conversations", params={"labeled": "not_by_me"}).json()
    assert not_mine["total"] == 23


def test_detail_hides_other_labelers_labels(clinician: TestClient, seeded) -> None:
    detail = a_conversation(clinician)
    # The seed author labeled this conversation; this clinician sees none of it.
    assert detail["labels"] == []
    assert [turn["index"] for turn in detail["conversation"]["turns"]] == list(
        range(len(detail["conversation"]["turns"]))
    )


def test_label_on_two_sided_category_needs_a_direction(clinician: TestClient) -> None:
    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    url = f"{API}/conversations/{detail['conversation']['id']}/labels"

    missing = clinician.post(url, json=label_body(detail, ids["A3"]))
    assert missing.status_code == 422
    assert "two-sided" in missing.json()["detail"]
    assert "over, under" in missing.json()["detail"]

    wrong = clinician.post(url, json=label_body(detail, ids["A3"], direction="sideways"))
    assert wrong.status_code == 422

    ok = clinician.post(url, json=label_body(detail, ids["A3"], direction="under"))
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["direction"] == "under"
    assert body["direction_label"]
    assert body["category_code"] == "A3"
    assert body["taxonomy_version"] == "0.1"

    b1 = clinician.post(url, json=label_body(detail, ids["B1"], direction="over_trusted"))
    assert b1.status_code == 201


def test_direction_on_a_one_sided_category_is_refused(clinician: TestClient) -> None:
    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    url = f"{API}/conversations/{detail['conversation']['id']}/labels"
    response = clinician.post(url, json=label_body(detail, ids["A1"], direction="over"))
    assert response.status_code == 422
    assert "does not take a direction" in response.json()["detail"]


def test_a_label_can_point_to_two_turns_but_not_three(clinician: TestClient) -> None:
    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    turns = detail["conversation"]["turns"]
    url = f"{API}/conversations/{detail['conversation']['id']}/labels"

    two = clinician.post(
        url, json=label_body(detail, ids["B4"], turn_ids=[turns[1]["id"], turns[3]["id"]])
    )
    assert two.status_code == 201, two.text
    assert two.json()["turn_indexes"] == [1, 3]

    three = clinician.post(
        url, json=label_body(detail, ids["B4"], turn_ids=[t["id"] for t in turns[:3]])
    )
    assert three.status_code == 422


def test_conversation_level_label_and_turn_from_another_conversation(
    clinician: TestClient,
) -> None:
    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    url = f"{API}/conversations/{detail['conversation']['id']}/labels"

    whole = clinician.post(
        url, json=label_body(detail, ids["A9"], level="conversation", turn_ids=[])
    )
    assert whole.status_code == 201
    assert whole.json()["turn_ids"] == []

    items = clinician.get(f"{API}/conversations").json()["items"]
    other_id = next(i["id"] for i in items if i["id"] != detail["conversation"]["id"])
    other = clinician.get(f"{API}/conversations/{other_id}").json()
    foreign = clinician.post(
        url, json=label_body(detail, ids["A2"], turn_ids=[other["conversation"]["turns"][0]["id"]])
    )
    assert foreign.status_code == 422
    assert "own conversation" in foreign.json()["detail"]


def test_labels_are_listed_and_can_be_removed_by_their_labeler(
    clinician: TestClient, seeded, db: Session
) -> None:
    from tests.conftest import login

    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    conversation_id = detail["conversation"]["id"]
    created = clinician.post(
        f"{API}/conversations/{conversation_id}/labels", json=label_body(detail, ids["A6"])
    ).json()
    listed = clinician.get(f"{API}/conversations/{conversation_id}").json()["labels"]
    assert [label["id"] for label in listed] == [created["id"]]

    other = login(seeded, "dr-b", "clinician")
    assert other.delete(f"{API}/labels/{created['id']}").status_code == 404
    assert other.get(f"{API}/conversations/{conversation_id}").json()["labels"] == []

    assert clinician.delete(f"{API}/labels/{created['id']}").status_code == 204
    assert db.get(Label, created["id"]) is None


def test_admin_can_remove_any_label(clinician: TestClient, admin: TestClient) -> None:
    detail = a_conversation(clinician)
    ids = category_ids(clinician)
    created = clinician.post(
        f"{API}/conversations/{detail['conversation']['id']}/labels",
        json=label_body(detail, ids["A6"]),
    ).json()
    assert admin.delete(f"{API}/labels/{created['id']}").status_code == 204


def test_testers_and_signed_out_users_cannot_label(
    tester: TestClient, anon: TestClient, db: Session
) -> None:
    conversation = db.scalars(select(Conversation)).first()
    assert conversation is not None
    assert tester.get(f"{API}/conversations").status_code == 403
    assert tester.get(f"{API}/conversations/{conversation.id}").status_code == 403
    assert tester.get(f"{API}/taxonomy").status_code == 403
    assert anon.get(f"{API}/conversations").status_code == 401
    body = {"category_id": 1, "level": "conversation", "severity": 1}
    assert (
        tester.post(f"{API}/conversations/{conversation.id}/labels", json=body).status_code == 403
    )


def test_unknown_conversation_and_category(clinician: TestClient) -> None:
    assert clinician.get(f"{API}/conversations/999999").status_code == 404
    detail = a_conversation(clinician)
    response = clinician.post(
        f"{API}/conversations/{detail['conversation']['id']}/labels",
        json=label_body(detail, 999999),
    )
    assert response.status_code == 422


def test_admin_view_shows_every_label_with_its_labeler(admin: TestClient, db: Session) -> None:
    conversation = db.scalars(
        select(Conversation).where(Conversation.seed_key.is_not(None)).order_by(Conversation.id)
    ).first()
    assert conversation is not None
    response = admin.get(f"{API}/admin/conversations/{conversation.id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_seed"] is True
    assert body["scenario_note"]
    assert body["labels"]
    assert body["labels"][0]["labeler"] == "seed-author"
    assert body["consent"]["basis"] == "synthetic_seed"
    assert body["turns"][0]["raw_text"]


def test_admin_view_is_closed_to_other_roles(clinician: TestClient, tester: TestClient) -> None:
    assert clinician.get(f"{API}/admin/conversations/1").status_code == 403
    assert tester.get(f"{API}/admin/conversations/1").status_code == 403
