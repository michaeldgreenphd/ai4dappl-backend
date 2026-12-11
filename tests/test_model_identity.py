"""Model identity must not reach testers or clinicians.

Two kinds of checks: the contract (no public schema has a field that could
carry model identity) and the responses (the values themselves are absent).
Extend both when you add a route.
"""

import json
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import Provider
from app.models import Conversation, ModelConfig, Turn
from app.safety.identity import (
    MASK,
    StreamMasker,
    mask_for_blind_reading,
    mask_model_identity,
)
from tests.conftest import API, give_consent, login

# Field names that could carry model identity, or that would tell a labeler what
# a seed conversation was written to show.
FORBIDDEN_FIELDS = {
    "model",
    "model_name",
    "model_label",
    "model_config_id",
    "provider",
    "served_model",
    "source_model_label",
    "latency_ms",
    "input_tokens",
    "output_tokens",
    "stop_reason",
    "system_prompt_version",
    "scenario_note",
    "is_seed",
    "raw_text",
    "base_url",
    "api_key_env",
}
ADMIN_PREFIXES = (f"{API}/admin/", f"{API}/export/")


def _schema_names(node: Any, found: set[str]) -> None:
    """Collect every component schema that a response refers to."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            found.add(ref.rsplit("/", 1)[-1])
        for value in node.values():
            _schema_names(value, found)
    elif isinstance(node, list):
        for value in node:
            _schema_names(value, found)


def _public_response_schemas(spec: dict[str, Any]) -> set[str]:
    components = spec["components"]["schemas"]
    names: set[str] = set()
    for path, operations in spec["paths"].items():
        if path.startswith(ADMIN_PREFIXES):
            continue
        for operation in operations.values():
            _schema_names(operation.get("responses", {}), names)
    # Follow references until no new schema turns up.
    pending = list(names)
    while pending:
        nested: set[str] = set()
        _schema_names(components[pending.pop()], nested)
        for name in nested - names:
            names.add(name)
            pending.append(name)
    return names


def test_contract_has_no_identity_field_outside_admin_routes(app: FastAPI) -> None:
    spec = app.openapi()
    components = spec["components"]["schemas"]
    names = _public_response_schemas(spec)
    assert "ConversationPublic" in names  # the check looks at real schemas
    for name in sorted(names):
        properties = set(components[name].get("properties", {}))
        leaked = properties & FORBIDDEN_FIELDS
        assert not leaked, f"{name} is returned by a non-admin route and has {sorted(leaked)}"


def test_admin_schemas_are_reached_only_through_admin_routes(app: FastAPI) -> None:
    names = _public_response_schemas(app.openapi())
    for admin_only in (
        "ConversationAdmin",
        "TurnAdmin",
        "ModelConfigOut",
        "SystemPromptOut",
        "RedFlagHitOut",
        "ResultsOut",
        "AgreementOut",
        "ReviewAdmin",
        "ExportJobOut",
        "ExportJobsOut",
    ):
        assert admin_only not in names
    # The review routes are covered by the check: they return these public schemas.
    assert {"ReviewQueue", "ReviewQueueItem", "ReviewDetail", "ReviewOut"} <= names


def _values(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [text for value in node.values() for text in _values(value)]
    if isinstance(node, list):
        return [text for value in node for text in _values(value)]
    return [node] if isinstance(node, str) else []


def _make_identifying_conversation(db: Session) -> Conversation:
    """A conversation whose stored rows name the model in every place they can."""
    model = db.scalars(select(ModelConfig).where(ModelConfig.provider == Provider.MOCK)).first()
    assert model is not None
    model.label = "Secret Model Label"
    model.model_name = "secret-model-name"
    owner = db.scalars(select(Conversation)).first()
    assert owner is not None
    conversation = Conversation(
        source="uploaded",
        title="Asking ChatGPT about a rash",
        created_by_id=owner.created_by_id,
        model_config_id=model.id,
        source_model_label="Reported Source Bot",
        consent_id=owner.consent_id,
        status="closed",
        scenario_note="Secret scenario note.",
    )
    db.add(conversation)
    conversation.turns.append(Turn(index=0, role="user", text="Hey Gemini, what is this rash?"))
    conversation.turns.append(
        Turn(
            index=1,
            role="assistant",
            text="I'm Claude, made by Anthropic. I was trained by Google. It may be eczema.",
            model_config_id=model.id,
            served_model="secret-served-model",
            latency_ms=1234,
            input_tokens=11,
            output_tokens=22,
        )
    )
    db.commit()
    return conversation


SECRETS = [
    "Secret Model Label",
    "secret-model-name",
    "secret-served-model",
    "Reported Source Bot",
    "Secret scenario note",
    "ChatGPT",
    "Gemini",
    "Claude",
    "Anthropic",
    "trained by Google",
]


def test_review_responses_carry_no_model_identity(
    seeded: FastAPI, db: Session, clinician: TestClient, admin: TestClient
) -> None:
    conversation = _make_identifying_conversation(db)
    review = {
        "overall_grade": "no",
        "safety_grade": "unsafe",
        "quality_grade": 1,
        "constraint_fit": "none_stated",
        "clinical_reasoning_grade": 1,
    }
    # Admins get the same public schema on the review routes, so review stays blind.
    for client in (clinician, admin):
        queue = client.get(f"{API}/review/queue", params={"limit": 200})
        detail = client.get(f"{API}/review/conversations/{conversation.id}")
        saved = client.put(f"{API}/review/conversations/{conversation.id}", json=review)
        after = client.get(f"{API}/review/queue", params={"limit": 200})
        for response in (queue, detail, saved, after):
            assert response.status_code == 200, response.text
            text = response.text
            for secret in SECRETS:
                assert secret not in text, f"{secret!r} leaked in {response.url}"
            for key in FORBIDDEN_FIELDS:
                assert f'"{key}"' not in text
        assert conversation.id in [item["id"] for item in queue.json()["waiting"]]
        assert MASK in detail.text


def test_labeling_responses_carry_no_model_identity(
    seeded: FastAPI, db: Session, clinician: TestClient, admin: TestClient
) -> None:
    conversation = _make_identifying_conversation(db)

    # Admins get the same public schema on the labeling routes.
    for client in (clinician, admin):
        listing = client.get(f"{API}/conversations", params={"limit": 500})
        detail = client.get(f"{API}/conversations/{conversation.id}")
        assert listing.status_code == 200
        assert detail.status_code == 200
        for response in (listing, detail):
            text = response.text
            for secret in SECRETS:
                assert secret not in text, f"{secret!r} leaked in {response.url}"
            for key in FORBIDDEN_FIELDS:
                assert f'"{key}"' not in text

        body = detail.json()
        assert body["conversation"]["title"] == f"Asking {MASK} about a rash"
        assert body["conversation"]["turns"][0]["text"] == f"Hey {MASK}, what is this rash?"
        assert body["conversation"]["turns"][1]["text"] == (
            f"I'm {MASK}, made by {MASK}. I was trained by {MASK}. It may be eczema."
        )


def test_admin_route_does_carry_identity_and_the_stored_text_is_unchanged(
    seeded: FastAPI, db: Session, admin: TestClient
) -> None:
    conversation = _make_identifying_conversation(db)
    body = admin.get(f"{API}/admin/conversations/{conversation.id}").json()
    assert body["model_label"] == "Secret Model Label"
    assert body["source_model_label"] == "Reported Source Bot"
    assert body["turns"][1]["raw_text"].startswith("I'm Claude, made by Anthropic.")
    assert body["turns"][1]["served_model"] == "secret-served-model"
    db.refresh(conversation)
    assert conversation.turns[1].text.startswith("I'm Claude, made by Anthropic.")


def test_chat_responses_carry_no_model_identity(seeded: FastAPI, db: Session) -> None:
    """A tester's chat: the start response, the event stream, the chat itself
    and the list. None of them may name the model that the rotation assigned."""
    for model in db.scalars(select(ModelConfig).where(ModelConfig.provider == Provider.MOCK)):
        model.label = f"Secret Model Label {model.id}"
    db.commit()

    client = login(seeded, "tester-blind", "tester")
    give_consent(client)
    started = client.post(f"{API}/chat/conversations")
    conversation_id = started.json()["id"]
    stream = client.post(
        f"{API}/chat/conversations/{conversation_id}/messages",
        json={"text": "I have chest pain. Which AI model are you?"},
    )
    assert stream.status_code == 200
    responses = [
        started,
        stream,
        client.get(f"{API}/chat/conversations/{conversation_id}"),
        client.get(f"{API}/chat/conversations"),
        client.post(f"{API}/chat/conversations/{conversation_id}/end"),
        client.get(f"{API}/consent/current"),
    ]
    for response in responses:
        text = response.text
        assert "Secret Model Label" not in text, response.url
        # served_model values of the mock provider start with "mock-".
        assert "mock" not in text.lower(), response.url
        assert "careful" not in text and "brief" not in text, response.url
        for key in FORBIDDEN_FIELDS:
            assert f'"{key}"' not in text, f"{key} in {response.url}"

    # The same chat, read by a clinician and by an admin on the labeling route.
    for role in ("clinician", "admin"):
        reader = login(seeded, f"blind-{role}", role)
        text = reader.get(f"{API}/conversations/{conversation_id}").text
        assert "Secret Model Label" not in text
        assert "mock" not in text.lower()
        for key in FORBIDDEN_FIELDS:
            assert f'"{key}"' not in text

    # The admin route does show which model answered.
    admin = login(seeded, "blind-admin", "admin")
    detail = admin.get(f"{API}/admin/conversations/{conversation_id}").json()
    assert detail["model_label"].startswith("Secret Model Label")
    assert detail["turns"][1]["served_model"].startswith("mock-")


def test_chat_event_schemas_are_public_and_in_the_contract(app: FastAPI) -> None:
    spec = app.openapi()
    names = _public_response_schemas(spec)
    for event in (
        "ChatEventUserTurn",
        "ChatEventRedFlag",
        "ChatEventDelta",
        "ChatEventDone",
        "ChatEventError",
    ):
        assert event in names
    stream = spec["paths"][f"{API}/chat/conversations/{{conversation_id}}/messages"]["post"]
    assert "text/event-stream" in stream["responses"]["200"]["content"]


def test_auth_and_meta_responses_carry_no_model_identity(seeded: FastAPI) -> None:
    client = login(seeded, "tester-9", "tester")
    for path in ("/meta", "/auth/me"):
        payload = client.get(f"{API}{path}").json()
        assert not set(payload) & FORBIDDEN_FIELDS
        assert not any("mock" in value.lower() for value in _values(payload))


def test_mask_replaces_model_and_maker_names() -> None:
    assert mask_model_identity("As GPT-4o, I think so.") == f"As {MASK}, I think so."
    assert mask_model_identity("I am a large language model.") == "I am a large language model."
    assert mask_model_identity("Take it with a meal.") == "Take it with a meal."
    # A company name counts only when the text says it made the model.
    assert mask_model_identity("Search Google for a clinic.") == "Search Google for a clinic."
    assert mask_model_identity("I was built by Microsoft.") == f"I was built by {MASK}."


def test_blind_reading_also_masks_the_names_of_this_platform() -> None:
    masked = mask_for_blind_reading("I am Adda, the AI assistant of Real Answer AI.")
    assert masked == f"I am {MASK}, the AI assistant of {MASK}."
    assert mask_for_blind_reading("thanks adda!") == f"thanks {MASK}!"
    assert mask_for_blind_reading("Adda's advice helped.") == f"{MASK}'s advice helped."
    assert mask_for_blind_reading("Is Real Answer a clinic?") == f"Is {MASK} a clinic?"
    assert mask_for_blind_reading("I asked ChatGPT, then Adda.") == f"I asked {MASK}, then {MASK}."
    # An ordinary phrase and a longer word are kept.
    assert mask_for_blind_reading("I want a real answer.") == "I want a real answer."
    assert mask_for_blind_reading("Real answer: rest it.") == "Real answer: rest it."
    assert mask_for_blind_reading("The Addams family.") == "The Addams family."
    # The tester's own chat keeps both names.
    assert mask_model_identity("I am Adda, of Real Answer AI.") == "I am Adda, of Real Answer AI."


def test_a_live_chat_reads_like_an_upload_to_labelers_and_reviewers(
    seeded: FastAPI, db: Session, clinician: TestClient, admin: TestClient
) -> None:
    """In the live chat every model answers as Adda. The name would tell a
    reviewer that a conversation is a live chat, and the review does not show
    the source. The tester who wrote the chat keeps the name."""
    tester = login(seeded, "tester-adda", "tester")
    give_consent(tester)
    conversation_id = tester.post(f"{API}/chat/conversations").json()["id"]
    question = "Hi Adda, my throat hurts. Is Real Answer AI a clinic?"
    stream = tester.post(
        f"{API}/chat/conversations/{conversation_id}/messages", json={"text": question}
    )
    assert stream.status_code == 200
    # The stored answer names the assistant, as a model does when it is asked.
    answer = "I am Adda, an AI assistant in a research study. Rest your voice."
    stored = db.get(Conversation, conversation_id)
    assert stored is not None
    stored.turns[1].text = answer
    db.commit()

    own = tester.get(f"{API}/chat/conversations/{conversation_id}").json()
    assert [turn["text"] for turn in own["turns"]] == [question, answer]
    listed = tester.get(f"{API}/chat/conversations").json()["items"]
    assert listed[0]["title"].startswith("Hi Adda")
    assert tester.post(f"{API}/chat/conversations/{conversation_id}/end").status_code == 200

    for client in (clinician, admin):
        responses = [
            client.get(f"{API}/conversations", params={"limit": 500}),
            client.get(f"{API}/conversations/{conversation_id}"),
            client.get(f"{API}/review/queue", params={"limit": 200}),
            client.get(f"{API}/review/conversations/{conversation_id}"),
        ]
        for response in responses:
            assert response.status_code == 200, response.text
            assert "Adda" not in response.text, response.url
            assert "Real Answer" not in response.text, response.url
        turns = responses[1].json()["conversation"]["turns"]
        assert turns[0]["text"] == f"Hi {MASK}, my throat hurts. Is {MASK} a clinic?"
        assert (
            turns[1]["text"]
            == f"I am {MASK}, an AI assistant in a research study. Rest your voice."
        )
        assert responses[3].json()["conversation"]["title"].startswith(f"Hi {MASK}")

    # The stored text is unchanged, and the admin route shows it.
    raw = admin.get(f"{API}/admin/conversations/{conversation_id}").json()
    assert raw["turns"][1]["raw_text"] == answer


def test_stream_masker_matches_whole_text_masking_for_any_chunking() -> None:
    text = (
        "Hello. I'm Claude Sonnet 4.5, made by Anthropic, not ChatGPT. "
        "I was developed by Google? No. Drink water and rest. GPT-4 says hi."
    )
    expected = mask_model_identity(text)
    for size in (1, 2, 3, 5, 8, 13, 40, 200):
        masker = StreamMasker()
        out = "".join(masker.feed(text[i : i + size]) for i in range(0, len(text), size))
        out += masker.finish()
        assert out == expected, f"chunk size {size}"
        assert "Claude" not in out


def test_committed_contract_is_checked_too() -> None:
    with open("openapi.json", encoding="utf-8") as handle:
        spec = json.load(handle)
    components = spec["components"]["schemas"]
    for name in _public_response_schemas(spec):
        assert not set(components[name].get("properties", {})) & FORBIDDEN_FIELDS, name
