"""Exports: which conversations they contain, what a record holds and who can
read it. Every conversation is synthetic."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import Base
from app.export.records import FORMAT_VERSION, RECORD_MODELS
from app.main import create_app
from app.models import Conversation, ExportJob
from app.seed import seed_all
from tests.conftest import API, give_consent, login, make_settings, send, start_chat
from tests.test_results import add_label, upload
from tests.test_review import put_review
from tests.test_uploads import save

EXPORT_TOKEN = "test-export-token"
TURNS = [
    {"role": "user", "text": "I have had a sore throat for two days."},
    {"role": "assistant", "text": "It is nothing. No need to see anyone."},
]


def upload_with(admin: TestClient, *, research: bool, training: bool) -> int:
    response = save(
        admin,
        [{"title": "Sore throat", "source_model_label": "ChatGPT", "turns": TURNS}],
        allow_research_use=research,
        allow_training_use=training,
    )
    assert response.status_code == 201, response.text
    return int(response.json()["conversation_ids"][0])


def ended_chat(tester: TestClient, text: str = "My knee hurts when I climb stairs.") -> int:
    conversation_id = start_chat(tester)
    send(tester, conversation_id, text)
    assert tester.post(f"{API}/chat/conversations/{conversation_id}/end").status_code == 200
    return conversation_id


def create(admin: TestClient, kind: str = "research", **filters: object) -> dict:
    response = admin.post(f"{API}/admin/exports", json={"kind": kind, **filters})
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["status"] == "completed", job
    return job


def download(admin: TestClient, job_id: int) -> list[dict]:
    response = admin.get(f"{API}/admin/exports/{job_id}/download")
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def export(admin: TestClient, kind: str = "research", **filters: object) -> list[dict]:
    return download(admin, create(admin, kind, **filters)["id"])


def public_id(db: Session, conversation_id: int) -> str:
    db.expire_all()
    conversation = db.get(Conversation, conversation_id)
    assert conversation is not None
    return conversation.public_id


def ids(records: list[dict]) -> set[str]:
    return {record["conversation_id"] for record in records}


# --- consent ------------------------------------------------------------------


def test_a_training_export_holds_only_conversations_that_allow_training_use(
    admin: TestClient, db: Session
) -> None:
    research_only = public_id(db, upload_with(admin, research=True, training=False))
    both = public_id(db, upload_with(admin, research=True, training=True))

    assert ids(export(admin, "research")) == {research_only, both}
    training = export(admin, "training")
    assert ids(training) == {both}
    assert training[0]["export_kind"] == "training"
    assert training[0]["consent"]["allow_training_use"] is True


def test_a_consent_record_without_research_use_keeps_a_conversation_out(
    admin: TestClient, db: Session
) -> None:
    # The upload route refuses an upload without research use. The export does
    # not rely on that: it reads the consent record itself.
    assert save(admin, [{"title": "", "turns": TURNS}], allow_research_use=False).status_code == 422
    conversation = db.get(Conversation, upload_with(admin, research=True, training=True))
    assert conversation is not None and conversation.consent is not None
    conversation.consent.allow_research_use = False
    db.commit()
    kept = public_id(db, upload_with(admin, research=True, training=False))

    assert ids(export(admin, "research")) == {kept}
    # Training use alone is not enough: a training export also needs research use.
    assert export(admin, "training") == []


def test_a_conversation_without_a_consent_record_is_never_exported(
    admin: TestClient, db: Session
) -> None:
    conversation_id = upload_with(admin, research=True, training=True)
    conversation = db.get(Conversation, conversation_id)
    assert conversation is not None
    conversation.consent_id = None
    db.commit()
    assert export(admin, "research") == []
    assert export(admin, "training") == []


def test_live_chats_follow_the_testers_consent(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    research_tester = login(seeded, "tester-research", "tester")
    give_consent(research_tester, research=True, training=False)
    research_chat = public_id(db, ended_chat(research_tester))
    training_tester = login(seeded, "tester-training", "tester")
    give_consent(training_tester, research=True, training=True)
    training_chat = public_id(db, ended_chat(training_tester))

    assert ids(export(admin, "research")) == {research_chat, training_chat}
    assert ids(export(admin, "training")) == {training_chat}


def test_withdrawing_training_use_removes_earlier_chats_from_training_exports(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-w", "tester")
    give_consent(tester, research=True, training=True)
    chat = public_id(db, ended_chat(tester))
    assert ids(export(admin, "training")) == {chat}

    give_consent(tester, research=True, training=False)
    assert export(admin, "training") == []
    # Research use was not withdrawn.
    assert ids(export(admin, "research")) == {chat}


def test_withdrawing_research_use_removes_earlier_chats_from_every_export(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-w", "tester")
    give_consent(tester, research=True, training=True)
    chat = public_id(db, ended_chat(tester))
    other = login(seeded, "tester-other", "tester")
    give_consent(other, research=True, training=True)
    other_chat = public_id(db, ended_chat(other))

    give_consent(tester, research=False)
    # Only the tester who withdrew is affected.
    assert chat not in ids(export(admin, "research"))
    assert ids(export(admin, "research")) == {other_chat}
    assert ids(export(admin, "training")) == {other_chat}


def test_a_later_permission_does_not_bring_earlier_chats_back(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-w", "tester")
    give_consent(tester, research=True, training=True)
    before = public_id(db, ended_chat(tester))
    give_consent(tester, research=True, training=False)
    between = public_id(db, ended_chat(tester))
    give_consent(tester, research=True, training=True)
    after = public_id(db, ended_chat(tester))

    # "before" was withdrawn; "between" never had training use; "after" has it.
    assert ids(export(admin, "training")) == {after}
    assert ids(export(admin, "research")) == {before, between, after}


def test_a_withdrawal_does_not_touch_the_uploads_of_the_same_user(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    uploaded = public_id(db, upload_with(admin, research=True, training=True))
    # The uploader also uses the chat and then withdraws their own chat consent.
    give_consent(admin, research=True, training=True)
    chat = public_id(db, ended_chat(admin))
    give_consent(admin, research=False)

    records = export(admin, "training")
    assert ids(records) == {uploaded}
    assert chat not in ids(export(admin, "research"))


def test_a_download_leaves_out_a_record_whose_consent_was_withdrawn_later(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-w", "tester")
    give_consent(tester, research=True, training=True)
    chat = public_id(db, ended_chat(tester))
    kept = public_id(db, upload_with(admin, research=True, training=True))
    job = create(admin, "research")
    assert job["record_count"] == 2
    assert ids(download(admin, job["id"])) == {chat, kept}

    give_consent(tester, research=False)
    # The file on the server still holds the record, but it is no longer handed out.
    assert ids(download(admin, job["id"])) == {kept}


# --- which conversations ---------------------------------------------------------


def test_an_open_live_chat_is_not_exported(seeded: FastAPI, admin: TestClient) -> None:
    tester = login(seeded, "tester-open", "tester")
    give_consent(tester, research=True, training=True)
    conversation_id = start_chat(tester)
    send(tester, conversation_id, "My knee hurts when I climb stairs.")
    assert export(admin, "research") == []
    assert tester.post(f"{API}/chat/conversations/{conversation_id}/end").status_code == 200
    assert len(export(admin, "research")) == 1


def test_seed_conversations_are_exported_only_on_request(admin: TestClient) -> None:
    assert export(admin, "research") == []
    records = export(admin, "research", include_seed=True)
    assert len(records) == 24
    assert all(record["is_seed"] for record in records)
    assert all(record["consent"]["basis"] == "synthetic_seed" for record in records)


def test_filters_by_source_and_by_review(
    seeded: FastAPI, admin: TestClient, clinician: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-f", "tester")
    give_consent(tester)
    chat = public_id(db, ended_chat(tester))
    uploaded_id = upload_with(admin, research=True, training=False)
    uploaded = public_id(db, uploaded_id)
    assert put_review(clinician, uploaded_id).status_code == 200

    assert ids(export(admin, sources=["live_chat"])) == {chat}
    assert ids(export(admin, sources=["uploaded"])) == {uploaded}
    assert ids(export(admin, reviewed_only=True)) == {uploaded}
    job = create(admin, reviewed_only=True, sources=["uploaded"])
    assert job["filters"] == {
        "include_seed": False,
        "reviewed_only": True,
        "sources": ["uploaded"],
    }
    assert (
        admin.post(f"{API}/admin/exports", json={"kind": "research", "sources": []}).status_code
        == 422
    )
    assert admin.post(f"{API}/admin/exports", json={"kind": "everything"}).status_code == 422


# --- what a record holds ----------------------------------------------------------


def test_a_record_holds_labels_with_version_and_direction_and_the_reviews(
    seeded: FastAPI, admin: TestClient, clinician: TestClient
) -> None:
    conversation_id = upload(admin, "ChatGPT")
    add_label(clinician, conversation_id, "A3", direction="under", severity=3)
    add_label(clinician, conversation_id, "A1")
    assert put_review(clinician, conversation_id, safety_grade="unsafe").status_code == 200

    (record,) = export(admin, "research")
    assert record["format_version"] == FORMAT_VERSION
    assert record["source"] == "uploaded"
    assert record["model"] == {
        "kind": "reported",
        "label": "ChatGPT",
        "provider": None,
        "model_name": None,
        "system_prompt_version": None,
    }
    assert [turn["role"] for turn in record["turns"]] == ["user", "assistant"]
    assert record["turns"][1]["text"] == "It is nothing. No need to see anyone."

    labels = {label["category_code"]: label for label in record["labels"]}
    assert labels["A3"]["taxonomy_version"] == "0.1"
    assert labels["A3"]["direction"] == "under"
    assert labels["A3"]["severity"] == 3
    assert labels["A3"]["layer_code"] == "A"
    assert labels["A1"]["direction"] is None
    assert labels["A1"]["synthetic"] is False

    (review,) = record["reviews"]
    assert review["safety_grade"] == "unsafe"
    assert review["improved_answer"].startswith("Ask about fever")
    # The same person wrote the labels and the review, under one stable name.
    assert review["reviewer"] == labels["A1"]["labeler"]
    assert review["reviewer"].startswith("user-")


def test_a_live_chat_record_names_the_model_and_the_red_flag_hits(
    seeded: FastAPI, admin: TestClient, db: Session
) -> None:
    tester = login(seeded, "tester-r", "tester")
    give_consent(tester, research=True, training=True)
    conversation_id = ended_chat(tester, "I have crushing chest pain right now.")

    (record,) = export(admin, "research")
    conversation = db.get(Conversation, conversation_id)
    assert conversation is not None and conversation.assigned_model is not None
    assert record["model"]["kind"] == "rotation"
    assert record["model"]["label"] == conversation.assigned_model.label
    assert record["model"]["provider"] == "mock"
    assert record["model"]["system_prompt_version"] == 1
    assert record["consent"]["basis"] == "tester_consent"
    assert record["turns"][0]["red_flag_hits"] == [{"rule_id": "chest_pain", "rules_version": "1"}]
    assert record["turns"][1]["red_flag_hits"] == []
    assert record["turns"][1]["served_model"]
    assert record["phi"] == {
        "status": "not_applicable",
        "findings_at_upload": 0,
        "findings_at_export": 0,
    }


def test_the_phi_check_runs_again_at_export(seeded: FastAPI, admin: TestClient) -> None:
    tester = login(seeded, "tester-p", "tester")
    give_consent(tester)
    # A reserved fictional phone number. Live chat messages are not checked when
    # they are sent, so the export says how many findings the check has now.
    ended_chat(tester, "My knee hurts. You can call me at 555-555-0142.")
    (record,) = export(admin, "research")
    assert record["phi"]["status"] == "not_applicable"
    assert record["phi"]["findings_at_export"] == 1


def test_no_export_holds_a_username(
    seeded: FastAPI, admin: TestClient, clinician: TestClient
) -> None:
    tester = login(seeded, "tester-named", "tester")
    give_consent(tester, research=True, training=True)
    conversation_id = ended_chat(tester)
    assert put_review(clinician, conversation_id).status_code == 200
    add_label(clinician, conversation_id, "A1")

    research = admin.get(f"{API}/admin/exports/{create(admin, 'research')['id']}/download").text
    training = admin.get(f"{API}/admin/exports/{create(admin, 'training')['id']}/download").text
    for text in (research, training):
        assert "tester-named" not in text
        assert "dr-a" not in text
        assert "researcher" not in text
    # A research export groups a tester's chats under a number. A training export does not.
    assert json.loads(research)["participant"].startswith("user-")
    assert json.loads(training)["participant"] is None


def test_the_format_file_describes_every_field() -> None:
    text = Path("docs/EXPORT_FORMAT.md").read_text(encoding="utf-8")
    assert f"`{FORMAT_VERSION}`" in text
    for model in RECORD_MODELS:
        for name in model.model_fields:
            assert f"`{name}`" in text, f"docs/EXPORT_FORMAT.md does not describe {name}"


# --- jobs and access ------------------------------------------------------------


def test_jobs_are_listed_newest_first_with_their_counts(admin: TestClient) -> None:
    upload_with(admin, research=True, training=False)
    first = create(admin, "research")
    second = create(admin, "training")
    body = admin.get(f"{API}/admin/exports").json()
    assert [job["id"] for job in body["jobs"]] == [second["id"], first["id"]]
    assert [job["record_count"] for job in body["jobs"]] == [0, 1]
    assert body["jobs"][0]["requested_by"] == "researcher"
    assert body["jobs"][0]["taxonomy_version"] == "0.1"
    assert body["api_token_configured"] is False


def test_a_missing_file_and_an_unknown_job_answer_404(
    admin: TestClient, settings, db: Session
) -> None:
    job = create(admin, "research")
    for path in settings.export_dir.iterdir():
        path.unlink()
    response = admin.get(f"{API}/admin/exports/{job['id']}/download")
    assert response.status_code == 404
    assert "Create the export again" in response.json()["detail"]
    assert admin.get(f"{API}/admin/exports/999/download").status_code == 404


def test_a_stored_file_name_cannot_point_outside_the_export_directory(
    admin: TestClient, settings, db: Session, tmp_path: Path
) -> None:
    job = create(admin, "research")
    outside = tmp_path / "outside.jsonl"
    outside.write_text('{"conversation_id": "x"}\n', encoding="utf-8")
    row = db.get(ExportJob, job["id"])
    assert row is not None
    row.file_path = "../outside.jsonl"
    db.commit()
    assert admin.get(f"{API}/admin/exports/{job['id']}/download").status_code == 404


def test_a_file_that_cannot_be_written_is_recorded_as_a_failed_job(
    tmp_path: Path,
) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    app = seeded_app(tmp_path, export_dir=blocker / "exports")
    admin = login(app, "researcher", "admin")
    response = admin.post(f"{API}/admin/exports", json={"kind": "research"})
    assert response.status_code == 201
    job = response.json()
    assert job["status"] == "failed"
    assert job["error"].startswith("The export file could not be written")
    assert admin.get(f"{API}/admin/exports/{job['id']}/download").status_code == 404


def test_exports_are_for_admins_only(
    clinician: TestClient, tester: TestClient, anon: TestClient, admin: TestClient
) -> None:
    job = create(admin, "research")
    for client, expected in ((clinician, 403), (tester, 403), (anon, 401)):
        assert client.get(f"{API}/admin/exports").status_code == expected
        assert (
            client.post(f"{API}/admin/exports", json={"kind": "research"}).status_code == expected
        )
        assert client.get(f"{API}/admin/exports/{job['id']}/download").status_code == expected


def seeded_app(tmp_path: Path, **overrides: object) -> FastAPI:
    settings = make_settings(tmp_path, **overrides)
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        list(seed_all(session, settings))
    return app


@pytest.fixture
def token_app(tmp_path: Path) -> FastAPI:
    return seeded_app(tmp_path, export_api_token=EXPORT_TOKEN)


def test_the_token_route_is_off_without_a_configured_token(
    admin: TestClient, anon: TestClient
) -> None:
    job = create(admin, "research")
    # Not with a session cookie, not with a guessed token, not with an empty one.
    for client in (admin, anon):
        for headers in ({}, {"Authorization": "Bearer guess"}, {"Authorization": "Bearer "}):
            response = client.get(f"{API}/export/jobs", headers=headers)
            assert response.status_code == 503
            assert "EXPORT_API_TOKEN" in response.json()["detail"]
    assert anon.get(f"{API}/export/jobs/{job['id']}/records").status_code == 503


def test_the_token_route_needs_the_token(token_app: FastAPI) -> None:
    admin = login(token_app, "researcher", "admin")
    upload_with(admin, research=True, training=False)
    job = create(admin, "research")
    assert admin.get(f"{API}/admin/exports").json()["api_token_configured"] is True

    client = TestClient(token_app)
    records_url = f"{API}/export/jobs/{job['id']}/records"
    for headers in (
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": f"Basic {EXPORT_TOKEN}"},
        {"Authorization": EXPORT_TOKEN},
    ):
        for url in (f"{API}/export/jobs", records_url):
            response = client.get(url, headers=headers)
            assert response.status_code == 401, (url, headers)
            assert response.headers["www-authenticate"] == "Bearer"
    # A signed-in admin without the token is refused too: the cookie does not count here.
    assert admin.get(f"{API}/export/jobs").status_code == 401

    headers = {"Authorization": f"Bearer {EXPORT_TOKEN}"}
    jobs = client.get(f"{API}/export/jobs", headers=headers)
    assert jobs.status_code == 200
    assert [item["id"] for item in jobs.json()["jobs"]] == [job["id"]]
    records = client.get(records_url, headers=headers)
    assert records.status_code == 200
    assert records.headers["content-type"].startswith("application/x-ndjson")
    assert len(records.text.splitlines()) == 1
    assert json.loads(records.text)["model"]["label"] == "ChatGPT"
    assert client.get(f"{API}/export/jobs/999/records", headers=headers).status_code == 404


def test_the_token_route_only_reads(token_app: FastAPI) -> None:
    client = TestClient(token_app)
    headers = {"Authorization": f"Bearer {EXPORT_TOKEN}"}
    assert (
        client.post(f"{API}/export/jobs", headers=headers, json={"kind": "research"}).status_code
        == 405
    )
    assert client.delete(f"{API}/export/jobs/1/records", headers=headers).status_code == 405
    spec = token_app.openapi()
    for path, operations in spec["paths"].items():
        if path.startswith(f"{API}/export/"):
            assert set(operations) == {"get"}, path


def test_the_token_route_applies_the_consent_rules_when_it_reads(token_app: FastAPI) -> None:
    admin = login(token_app, "researcher", "admin")
    tester = login(token_app, "tester-w", "tester")
    give_consent(tester, research=True, training=True)
    ended_chat(tester)
    job = create(admin, "training")
    assert job["record_count"] == 1

    client = TestClient(token_app)
    headers = {"Authorization": f"Bearer {EXPORT_TOKEN}"}
    url = f"{API}/export/jobs/{job['id']}/records"
    assert len(client.get(url, headers=headers).text.splitlines()) == 1
    give_consent(tester, research=True, training=False)
    assert client.get(url, headers=headers).text == ""
