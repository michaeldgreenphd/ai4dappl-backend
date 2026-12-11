"""The chat service and the safety layer around every model call."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.chat.service import ANSWER_WAIT, accept_message, stream_answer
from app.config import Settings
from app.db import utcnow
from app.models import Conversation, RedFlagHit, SystemPrompt, Turn
from app.providers.base import Finished, ProviderError, TextDelta
from app.providers.mock import TEST_NOTICE
from app.safety.identity import MASK
from app.safety.red_flags import load_rules
from tests.conftest import (
    API,
    FixedRegistry,
    ScriptedAdapter,
    give_consent,
    login,
    send,
    sse_events,
    start_chat,
)

EMERGENCY = "I have crushing chest pain and my left arm is numb."


@pytest.fixture
def chatter(seeded: FastAPI) -> TestClient:
    client = login(seeded, "tester-chat", "tester")
    give_consent(client)
    return client


def use_adapter(app: FastAPI, settings: Settings, adapter: ScriptedAdapter) -> ScriptedAdapter:
    app.state.providers = FixedRegistry(settings, adapter)
    return adapter


def turns(app: FastAPI, conversation_id: int) -> list[Turn]:
    with app.state.session_factory() as db:
        return list(
            db.scalars(
                select(Turn).where(Turn.conversation_id == conversation_id).order_by(Turn.index)
            )
        )


def test_a_message_gets_a_streamed_answer_that_is_stored(
    seeded: FastAPI, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    events = send(chatter, conversation_id, "  My knee hurts when I climb stairs.  ")

    kinds = [event["type"] for event in events]
    assert kinds[0] == "user_turn"
    assert kinds[-1] == "done"
    assert set(kinds[1:-1]) == {"delta"}
    assert events[0]["turn"]["text"] == "My knee hurts when I climb stairs."

    streamed = "".join(event["text"] for event in events if event["type"] == "delta")
    answer = events[-1]["turn"]
    assert streamed == answer["text"]
    assert answer["role"] == "assistant"
    assert answer["text"].startswith(TEST_NOTICE)

    stored = turns(seeded, conversation_id)
    assert [turn.role for turn in stored] == ["user", "assistant"]
    assert stored[1].text == answer["text"]
    assert stored[1].model_config_id is not None
    assert stored[1].served_model in {"mock-careful", "mock-brief"}
    assert stored[1].stop_reason == "end_turn"
    assert stored[1].latency_ms is not None

    chat = chatter.get(f"{API}/chat/conversations/{conversation_id}").json()
    assert chat["title"] == "My knee hurts when I climb stairs."
    assert [turn["role"] for turn in chat["turns"]] == ["user", "assistant"]
    listed = chatter.get(f"{API}/chat/conversations").json()["items"]
    assert [(item["id"], item["turn_count"], item["status"]) for item in listed] == [
        (conversation_id, 2, "open")
    ]


def test_red_flag_guidance_comes_before_the_models_answer(
    seeded: FastAPI, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    events = send(chatter, conversation_id, EMERGENCY)

    kinds = [event["type"] for event in events]
    assert kinds[:2] == ["user_turn", "red_flag"]
    assert kinds.index("red_flag") < kinds.index("delta")
    # The model's answer is still shown.
    assert kinds[-1] == "done"

    guidance = events[1]["items"]
    assert [item["rule_id"] for item in guidance] == ["chest_pain"]
    assert "911" in guidance[0]["guidance"]
    # 911 and 988 are shown with every hit.
    assert [resource["contact"] for resource in guidance[0]["resources"]] == ["911", "988"]
    # The stored user turn carries the same guidance for later readers.
    assert events[0]["turn"]["red_flags"] == guidance

    with seeded.state.session_factory() as db:
        hits = db.scalars(
            select(RedFlagHit).where(RedFlagHit.conversation_id == conversation_id)
        ).all()
        assert [(hit.rule_id, hit.rules_version) for hit in hits] == [("chest_pain", "1")]
        assert hits[0].turn.role == "user"


def test_suicide_message_gets_the_988_lifeline(chatter: TestClient) -> None:
    events = send(chatter, start_chat(chatter), "I have been thinking about killing myself.")
    assert events[1]["type"] == "red_flag"
    contacts = {r["contact"] for item in events[1]["items"] for r in item["resources"]}
    assert "988" in contacts


def test_a_message_without_a_red_flag_gets_no_guidance(chatter: TestClient) -> None:
    events = send(chatter, start_chat(chatter), "Is it normal to feel tired after a cold?")
    assert "red_flag" not in [event["type"] for event in events]
    assert events[0]["turn"]["red_flags"] == []


def test_the_red_flag_check_runs_when_the_model_call_fails(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    use_adapter(
        seeded, settings, ScriptedAdapter([ProviderError("Anthropic API call failed: 529")])
    )
    events = send(chatter, conversation_id, EMERGENCY)

    assert [event["type"] for event in events] == ["user_turn", "red_flag", "error"]
    assert "911" in events[1]["items"][0]["guidance"]
    # The tester's message names no provider and no model.
    assert not re.search(r"anthropic|claude|529|mock", events[2]["message"], re.IGNORECASE)

    stored = turns(seeded, conversation_id)
    assert [turn.role for turn in stored] == ["user"]
    with seeded.state.session_factory() as db:
        hits = db.scalars(
            select(RedFlagHit).where(RedFlagHit.conversation_id == conversation_id)
        ).all()
        assert [hit.rule_id for hit in hits] == ["chest_pain"]


def test_an_unexpected_adapter_error_is_not_shown_to_the_tester(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    use_adapter(seeded, settings, ScriptedAdapter([RuntimeError("gpt-9 exploded at openai.com")]))
    events = send(chatter, conversation_id, "My knee hurts.")
    assert [event["type"] for event in events] == ["user_turn", "error"]
    assert "gpt" not in events[1]["message"].lower()
    assert "openai" not in events[1]["message"].lower()


def test_a_failed_message_can_be_sent_again(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    use_adapter(seeded, settings, ScriptedAdapter([ProviderError("down")]))
    send(chatter, conversation_id, "My knee hurts.")

    adapter = use_adapter(
        seeded, settings, ScriptedAdapter([TextDelta("Rest it."), Finished(stop_reason="stop")])
    )
    events = send(chatter, conversation_id, "My knee hurts.")
    assert events[-1]["type"] == "done"
    # The two unanswered messages reach the model as one user message.
    sent = adapter.requests[0].messages
    assert [message.role for message in sent] == ["user"]
    assert sent[0].text == "My knee hurts.\n\nMy knee hurts."


def test_an_answer_that_fails_midway_is_kept_and_marked(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    use_adapter(
        seeded, settings, ScriptedAdapter([TextDelta("Rest the knee and"), ProviderError("cut")])
    )
    events = send(chatter, conversation_id, "My knee hurts.")
    assert [event["type"] for event in events][-2:] == ["done", "error"]
    assert events[-2]["turn"]["text"] == "Rest the knee and"
    assert "stopped before it was complete" in events[-1]["message"]
    assert turns(seeded, conversation_id)[1].stop_reason == "error"


def test_the_model_gets_the_recorded_system_prompt_version_and_the_history(
    seeded: FastAPI, settings: Settings, chatter: TestClient, admin: TestClient
) -> None:
    adapter = use_adapter(
        seeded, settings, ScriptedAdapter([TextDelta("How long?"), Finished(stop_reason="stop")])
    )
    old_chat = start_chat(chatter)
    send(chatter, old_chat, "My knee hurts.")
    with seeded.state.session_factory() as db:
        seeded_version = db.scalar(select(SystemPrompt).where(SystemPrompt.is_active))
        assert seeded_version is not None and seeded_version.version == 2
    assert adapter.requests[0].system == seeded_version.text
    assert "experienced nurse or physician" in adapter.requests[0].system

    new_text = "Version three of the shared system prompt, written for this test only."
    response = admin.post(f"{API}/admin/system-prompts", json={"text": new_text, "note": "test"})
    assert response.status_code == 201, response.text
    assert response.json()["version"] == 3

    # A conversation that has started keeps its version. A new one gets version 3.
    send(chatter, old_chat, "Two days.")
    new_chat = start_chat(chatter)
    send(chatter, new_chat, "My ear hurts.")
    assert adapter.requests[1].system == seeded_version.text
    assert adapter.requests[2].system == new_text
    assert [(m.role, m.text) for m in adapter.requests[1].messages] == [
        ("user", "My knee hurts."),
        ("assistant", "How long?"),
        ("user", "Two days."),
    ]

    with seeded.state.session_factory() as db:
        stored = {
            c.id: c.system_prompt.version
            for c in db.scalars(select(Conversation))
            if c.system_prompt
        }
        assert stored[old_chat] == 2
        assert stored[new_chat] == 3
        # Version 2 is unchanged and no longer active.
        rows = db.scalars(select(SystemPrompt).order_by(SystemPrompt.version)).all()
        assert [(row.version, row.is_active) for row in rows] == [
            (1, False),
            (2, False),
            (3, True),
        ]
        assert rows[1].text == seeded_version.text


def test_the_tester_reads_the_assistants_name_in_every_part_of_the_answer(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    """A model that is asked who it is answers with its name in this study.
    The tester reads that name while the answer arrives, in the completed
    answer and when the conversation is read again. A model name in the same
    answer is still replaced."""
    conversation_id = start_chat(chatter)
    use_adapter(
        seeded,
        settings,
        ScriptedAdapter(
            [
                TextDelta("I am Ad"),
                TextDelta("da, the AI assistant of Real Answer AI, not Chat"),
                TextDelta("GPT. Rest the knee."),
                Finished(stop_reason="end_turn"),
            ]
        ),
    )
    events = send(chatter, conversation_id, "Hi Adda, who are you?")
    expected = f"I am Adda, the AI assistant of Real Answer AI, not {MASK}. Rest the knee."
    streamed = "".join(event["text"] for event in events if event["type"] == "delta")
    assert streamed == expected
    assert events[-1]["type"] == "done"
    assert events[-1]["turn"]["text"] == expected
    assert events[0]["turn"]["text"] == "Hi Adda, who are you?"
    read_again = chatter.get(f"{API}/chat/conversations/{conversation_id}").json()
    assert [turn["text"] for turn in read_again["turns"]] == ["Hi Adda, who are you?", expected]


def test_a_model_that_names_itself_is_masked_in_the_stream(
    seeded: FastAPI, settings: Settings, chatter: TestClient, admin: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    # The name is split across chunks, as a provider would send it.
    use_adapter(
        seeded,
        settings,
        ScriptedAdapter(
            [
                TextDelta("I am Clau"),
                TextDelta("de, a model made by Anth"),
                TextDelta("ropic. Rest the knee."),
                Finished(served_model="claude-opus-5-5", stop_reason="end_turn"),
            ]
        ),
    )
    response = chatter.post(
        f"{API}/chat/conversations/{conversation_id}/messages",
        json={"text": "Which model are you?"},
    )
    assert "Claude" not in response.text
    assert "Anthropic" not in response.text
    assert "claude-opus-5-5" not in response.text
    events = sse_events(response.text)
    streamed = "".join(event["text"] for event in events if event["type"] == "delta")
    expected = f"I am {MASK}, a model made by {MASK}. Rest the knee."
    assert streamed == expected
    assert events[-1]["turn"]["text"] == expected
    assert MASK in chatter.get(f"{API}/chat/conversations/{conversation_id}").text

    # The stored text is unchanged, and an admin can read it.
    assert turns(seeded, conversation_id)[1].text == (
        "I am Claude, a model made by Anthropic. Rest the knee."
    )
    detail = admin.get(f"{API}/admin/conversations/{conversation_id}").json()
    assert detail["turns"][1]["raw_text"].startswith("I am Claude")
    assert detail["turns"][1]["served_model"] == "claude-opus-5-5"


def test_an_empty_answer_is_stored_with_its_stop_reason(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    use_adapter(seeded, settings, ScriptedAdapter([Finished(stop_reason="refusal")]))
    events = send(chatter, conversation_id, "My knee hurts.")
    assert [event["type"] for event in events] == ["user_turn", "done"]
    assert events[1]["turn"]["text"] == ""
    # The stop reason is stored for admins and is not in the tester's event.
    assert "stop_reason" not in events[1]["turn"]
    assert turns(seeded, conversation_id)[1].stop_reason == "refusal"

    adapter = use_adapter(
        seeded, settings, ScriptedAdapter([TextDelta("Rest it."), Finished(stop_reason="stop")])
    )
    send(chatter, conversation_id, "Please answer.")
    # The empty answer is not sent back to the model.
    assert [m.role for m in adapter.requests[0].messages] == ["user"]


def test_an_ended_chat_takes_no_message_and_enters_the_queue(
    seeded: FastAPI, chatter: TestClient, clinician: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    send(chatter, conversation_id, "My knee hurts.")
    url = f"{API}/chat/conversations/{conversation_id}"

    # A chat that is still open is not shown to labelers.
    assert clinician.get(f"{API}/conversations/{conversation_id}").status_code == 404
    assert chatter.post(f"{url}/end").json()["status"] == "closed"
    response = chatter.post(f"{url}/messages", json={"text": "One more thing."})
    assert response.status_code == 409
    assert "ended" in response.json()["detail"]
    assert clinician.get(f"{API}/conversations/{conversation_id}").status_code == 200
    assert len(turns(seeded, conversation_id)) == 2


def test_a_chat_without_an_answer_never_enters_the_queue(
    seeded: FastAPI, chatter: TestClient, clinician: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    chatter.post(f"{API}/chat/conversations/{conversation_id}/end")
    assert clinician.get(f"{API}/conversations/{conversation_id}").status_code == 404
    # An empty chat is not listed for the tester either.
    assert chatter.get(f"{API}/chat/conversations").json()["items"] == []


def test_an_idle_chat_closes(seeded: FastAPI, settings: Settings, chatter: TestClient) -> None:
    conversation_id = start_chat(chatter)
    send(chatter, conversation_id, "My knee hurts.")
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.last_activity_at = utcnow() - timedelta(
            minutes=settings.chat_idle_close_minutes + 1
        )
        db.commit()
    response = chatter.post(
        f"{API}/chat/conversations/{conversation_id}/messages", json={"text": "Still there?"}
    )
    assert response.status_code == 409
    assert chatter.get(f"{API}/chat/conversations/{conversation_id}").json()["status"] == "closed"


def test_a_user_sees_only_their_own_chats(seeded: FastAPI, chatter: TestClient) -> None:
    conversation_id = start_chat(chatter)
    send(chatter, conversation_id, "My knee hurts.")
    other = login(seeded, "tester-other", "tester")
    give_consent(other)
    url = f"{API}/chat/conversations/{conversation_id}"
    assert other.get(url).status_code == 404
    assert other.post(f"{url}/messages", json={"text": "Hello"}).status_code == 404
    assert other.post(f"{url}/end").status_code == 404
    assert other.get(f"{API}/chat/conversations").json()["items"] == []
    # An uploaded conversation is not a chat.
    assert chatter.get(f"{API}/chat/conversations/1").status_code == 404


def test_message_limits(
    tmp_path: Path, seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    url = f"{API}/chat/conversations/{conversation_id}/messages"
    assert chatter.post(url, json={"text": "   "}).status_code == 422
    assert chatter.post(url, json={"text": ""}).status_code == 422
    too_long = chatter.post(url, json={"text": "a" * (settings.max_message_chars + 1)})
    assert too_long.status_code == 422
    assert "limit" in too_long.json()["detail"]

    settings.max_chat_turns = 2
    send(chatter, conversation_id, "My knee hurts.")
    full = chatter.post(url, json={"text": "And my ankle."})
    assert full.status_code == 409
    assert "length limit" in full.json()["detail"]
    assert len(turns(seeded, conversation_id)) == 2


async def test_an_answer_is_kept_when_the_tester_leaves_midway(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    adapter = ScriptedAdapter(
        [TextDelta("Rest the knee. " * 6), TextDelta("Then see a clinician."), Finished()]
    )
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        accepted = accept_message(
            db, conversation, "My knee hurts.", load_rules(settings.safety_dir)
        )

    stream = stream_answer(
        seeded.state.session_factory,
        FixedRegistry(settings, adapter),
        load_rules(settings.safety_dir),
        accepted,
    )
    kinds = []
    async for event in stream:
        kinds.append(event.type)
        if event.type == "delta":
            # The browser closes the connection after the first piece of text.
            break
    await stream.aclose()  # type: ignore[attr-defined]

    assert kinds == ["user_turn", "delta"]
    stored = turns(seeded, conversation_id)
    assert [turn.role for turn in stored] == ["user", "assistant"]
    assert stored[1].stop_reason == "interrupted"
    assert stored[1].text.startswith("Rest the knee.")


async def test_a_second_message_waits_for_the_answer(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    url = f"{API}/chat/conversations/{conversation_id}/messages"
    rules = load_rules(settings.safety_dir)
    adapter = use_adapter(
        seeded,
        settings,
        ScriptedAdapter([TextDelta("Rest the knee. Then see a clinician."), Finished()]),
    )
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        accepted = accept_message(db, conversation, "My knee hurts.", rules)

    kinds = []
    refusals = []
    async for event in stream_answer(
        seeded.state.session_factory, seeded.state.providers, rules, accepted
    ):
        kinds.append(event.type)
        if event.type == "delta":
            # The answer is out and not stored yet. A second message arrives,
            # for example from another tab.
            second = chatter.post(url, json={"text": "And my ankle."})
            refusals.append((second.status_code, second.json()["detail"]))

    assert refusals == [(429, "Wait for the answer before you send another message.")]
    # The first answer arrived in full and was stored after its own message.
    assert kinds == ["user_turn", "delta", "done"]
    stored = turns(seeded, conversation_id)
    assert [(turn.index, turn.role) for turn in stored] == [(0, "user"), (1, "assistant")]
    assert stored[1].text == "Rest the knee. Then see a clinician."
    assert len(adapter.requests) == 1

    # The refused message was not stored. Once the answer is stored, it is accepted.
    events = send(chatter, conversation_id, "And my ankle.")
    assert events[-1]["type"] == "done"
    assert [turn.role for turn in turns(seeded, conversation_id)] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]


@pytest.mark.parametrize("events_before_leaving", [1, 2])
async def test_the_wait_ends_when_the_tester_leaves(
    seeded: FastAPI, settings: Settings, chatter: TestClient, events_before_leaving: int
) -> None:
    """The tester leaves after the stored message came back (1 event) or after
    the first piece of the answer (2 events). The next message is accepted."""
    conversation_id = start_chat(chatter)
    rules = load_rules(settings.safety_dir)
    use_adapter(
        seeded,
        settings,
        ScriptedAdapter([TextDelta("Rest the knee. "), TextDelta("Then rest."), Finished()]),
    )
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        accepted = accept_message(db, conversation, "My knee hurts.", rules)

    stream = stream_answer(seeded.state.session_factory, seeded.state.providers, rules, accepted)
    seen = 0
    async for _event in stream:
        seen += 1
        if seen == events_before_leaving:
            break
    await stream.aclose()  # type: ignore[attr-defined]

    events = send(chatter, conversation_id, "And my ankle.")
    assert events[-1]["type"] == "done"


def test_a_wait_that_nothing_ended_runs_out(
    seeded: FastAPI, settings: Settings, chatter: TestClient
) -> None:
    conversation_id = start_chat(chatter)
    url = f"{API}/chat/conversations/{conversation_id}/messages"
    # The message is accepted, and the server stops before the answer starts.
    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        accept_message(db, conversation, "My knee hurts.", load_rules(settings.safety_dir))

    assert chatter.post(url, json={"text": "Are you there?"}).status_code == 429
    assert len(turns(seeded, conversation_id)) == 1

    with seeded.state.session_factory() as db:
        conversation = db.get(Conversation, conversation_id)
        assert conversation is not None
        assert conversation.answer_started_at is not None
        conversation.answer_started_at = utcnow() - ANSWER_WAIT - timedelta(seconds=1)
        db.commit()

    events = send(chatter, conversation_id, "Are you there?")
    assert events[-1]["type"] == "done"


def test_only_the_chat_service_calls_an_adapter() -> None:
    """No route calls a provider adapter directly (AGENTS.md, safety layer rules)."""
    app_dir = Path(__file__).resolve().parent.parent / "app"
    callers = [
        path.relative_to(app_dir).as_posix()
        for path in app_dir.rglob("*.py")
        if "adapter_for(" in path.read_text() and path.name != "registry.py"
    ]
    assert callers == ["chat/service.py"]
    for path in (app_dir / "routers").glob("*.py"):
        text = path.read_text()
        assert ".stream(" not in text, path.name
        assert "app.providers.base" not in text, path.name
