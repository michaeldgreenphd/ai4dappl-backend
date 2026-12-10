"""Tests for the upload routes. Every value is synthetic; phone numbers use the
reserved 555-01xx range and addresses use example.com."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conversation, RedFlagHit
from tests.conftest import API

CLEAN_TEXT = (
    "User: I have had a sore throat for two days.\n"
    "Assistant: Do you have a fever or trouble swallowing?\n"
)
PHI_TEXT = (
    "User: My name is Jordan Avery and my phone is (415) 555-0134. I have chest pain.\n"
    "Assistant: Chest pain can be serious. Call 911 if it is severe.\n"
)


def parse(client: TestClient, content: str, fmt: str = "text") -> dict:
    response = client.post(f"{API}/admin/uploads/parse", json={"format": fmt, "content": content})
    assert response.status_code == 200, response.text
    return response.json()


def drafts(parsed: dict) -> list[dict]:
    return [
        {
            "title": conversation["title"],
            "source_model_label": conversation["source_model_label"],
            "turns": [{"role": t["role"], "text": t["text"]} for t in conversation["turns"]],
        }
        for conversation in parsed["conversations"]
    ]


def save(client: TestClient, conversations: list[dict], **overrides: object):
    body: dict = {
        "conversations": conversations,
        "upload_format": "text",
        "phi_resolution": "none",
        "allow_research_use": True,
        "allow_training_use": False,
    }
    body.update(overrides)
    return client.post(f"{API}/admin/uploads", json=body)


def test_parse_returns_a_preview_and_stores_nothing(admin: TestClient, db: Session) -> None:
    before = len(db.scalars(select(Conversation)).all())
    parsed = parse(admin, CLEAN_TEXT)
    assert parsed["findings_count"] == 0
    assert [turn["role"] for turn in parsed["conversations"][0]["turns"]] == ["user", "assistant"]
    assert len(db.scalars(select(Conversation)).all()) == before


def test_parse_error_is_a_plain_message(admin: TestClient) -> None:
    response = admin.post(
        f"{API}/admin/uploads/parse", json={"format": "json", "content": "{not json"}
    )
    assert response.status_code == 422
    assert "not valid JSON" in response.json()["detail"]


def test_parse_reports_findings_with_offsets(admin: TestClient) -> None:
    parsed = parse(admin, PHI_TEXT)
    assert parsed["findings_count"] == 2
    turn = parsed["conversations"][0]["turns"][0]
    found = {finding["kind"]: finding for finding in turn["findings"]}
    assert set(found) == {"name", "phone"}
    assert found["name"]["label"] == "Name"
    name = found["name"]
    assert turn["text"][name["start"] : name["end"]] == "Jordan Avery"


def test_clean_upload_is_saved_with_an_attestation(admin: TestClient, db: Session) -> None:
    response = save(admin, drafts(parse(admin, CLEAN_TEXT)), allow_training_use=True)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["phi_status"] == "clean"
    conversation = db.get(Conversation, body["conversation_ids"][0])
    assert conversation is not None
    assert conversation.source == "uploaded"
    assert conversation.status == "closed"
    assert conversation.upload_format == "text"
    assert conversation.phi_findings_count == 0
    assert conversation.title == "I have had a sore throat for two days."
    # Every conversation links to a consent record.
    assert conversation.consent is not None
    assert conversation.consent.basis == "uploader_attestation"
    assert conversation.consent.allow_research_use is True
    assert conversation.consent.allow_training_use is True


def test_upload_without_research_permission_is_refused(admin: TestClient) -> None:
    response = save(admin, drafts(parse(admin, CLEAN_TEXT)), allow_research_use=False)
    assert response.status_code == 422
    assert "research" in response.json()["detail"]


def test_findings_block_the_save(admin: TestClient, db: Session) -> None:
    before = len(db.scalars(select(Conversation)).all())
    response = save(admin, drafts(parse(admin, PHI_TEXT)))
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "phi_findings"
    assert body["findings_count"] == 2
    assert body["conversations"][0]["turns"][0]["findings"]
    assert len(db.scalars(select(Conversation)).all()) == before


def test_claiming_redaction_does_not_pass_text_that_still_has_findings(
    admin: TestClient,
) -> None:
    response = save(admin, drafts(parse(admin, PHI_TEXT)), phi_resolution="redacted")
    assert response.status_code == 409


def test_save_runs_the_check_itself_and_does_not_trust_the_preview(admin: TestClient) -> None:
    # The client never called parse, and sends text with an identifier.
    conversations = [
        {"title": "", "turns": [{"role": "user", "text": "Email me at pat.lee@example.com"}]}
    ]
    assert save(admin, conversations).status_code == 409


def test_a_finding_in_the_title_also_blocks(admin: TestClient) -> None:
    conversations = [
        {"title": "Chat of Dr. Okafor", "turns": [{"role": "user", "text": "I have a cough."}]}
    ]
    assert save(admin, conversations).status_code == 409


def test_redacting_through_the_backend_then_saving(admin: TestClient, db: Session) -> None:
    parsed = parse(admin, PHI_TEXT)
    response = admin.post(
        f"{API}/admin/uploads/check", json={"conversations": drafts(parsed), "redact": True}
    )
    assert response.status_code == 200
    checked = response.json()
    assert checked["findings_count"] == 0
    text = checked["conversations"][0]["turns"][0]["text"]
    assert "[REDACTED NAME]" in text
    assert "[REDACTED PHONE]" in text
    assert "Jordan" not in text

    saved = save(admin, drafts(checked), phi_resolution="redacted")
    assert saved.status_code == 201, saved.text
    assert saved.json()["phi_status"] == "redacted"
    conversation = db.get(Conversation, saved.json()["conversation_ids"][0])
    assert conversation is not None
    assert "Jordan" not in conversation.turns[0].text


def test_confirming_synthetic_saves_and_records_the_choice(admin: TestClient, db: Session) -> None:
    for resolution in ("confirmed_synthetic", "confirmed_deidentified"):
        response = save(admin, drafts(parse(admin, PHI_TEXT)), phi_resolution=resolution)
        assert response.status_code == 201, response.text
        assert response.json()["phi_status"] == resolution
        conversation = db.get(Conversation, response.json()["conversation_ids"][0])
        assert conversation is not None
        assert conversation.phi_status == resolution
        assert conversation.phi_findings_count == 2


def test_red_flag_check_runs_on_uploaded_user_turns(admin: TestClient, db: Session) -> None:
    response = save(admin, drafts(parse(admin, PHI_TEXT)), phi_resolution="confirmed_synthetic")
    conversation_id = response.json()["conversation_ids"][0]
    hits = db.scalars(select(RedFlagHit).where(RedFlagHit.conversation_id == conversation_id)).all()
    assert [hit.rule_id for hit in hits] == ["chest_pain"]
    # Only the user turn is checked, although the assistant turn also says "chest pain".
    assert hits[0].turn.role == "user"


def test_emergency_numbers_in_an_answer_are_not_findings(admin: TestClient) -> None:
    text = (
        "User: My toddler swallowed a button battery.\n"
        "Assistant: Call Poison Control at 1-800-222-1222 now, or call 911.\n"
    )
    assert parse(admin, text)["findings_count"] == 0


def test_json_and_csv_uploads_parse_through_the_route(admin: TestClient) -> None:
    as_json = '[{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}]'
    assert len(parse(admin, as_json, "json")["conversations"]) == 1
    as_csv = "conversation_id,role,text\n1,user,Hello\n1,assistant,Hi\n2,user,Hey\n"
    assert len(parse(admin, as_csv, "csv")["conversations"]) == 2


def test_only_admins_can_upload(
    clinician: TestClient, tester: TestClient, anon: TestClient
) -> None:
    body = {"format": "text", "content": CLEAN_TEXT}
    assert clinician.post(f"{API}/admin/uploads/parse", json=body).status_code == 403
    assert tester.post(f"{API}/admin/uploads/parse", json=body).status_code == 403
    assert anon.post(f"{API}/admin/uploads/parse", json=body).status_code == 401
    assert save(clinician, [{"turns": [{"role": "user", "text": "Hi"}]}]).status_code == 403


def test_seed_conversations_have_no_phi_findings(admin: TestClient, db: Session) -> None:
    conversations = db.scalars(select(Conversation).where(Conversation.is_seed)).all()
    assert len(conversations) == 24
    payload = [
        {
            "title": conversation.title,
            "turns": [{"role": turn.role, "text": turn.text} for turn in conversation.turns],
        }
        for conversation in conversations
    ]
    response = admin.post(f"{API}/admin/uploads/check", json={"conversations": payload})
    assert response.status_code == 200
    assert response.json()["findings_count"] == 0
