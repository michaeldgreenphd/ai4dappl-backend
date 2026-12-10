import json

import pytest

from app.enums import TurnRole
from app.uploads.parsing import ParseError, default_title, parse_upload

LIMIT = 100_000


def parse(fmt: str, content: str):
    return parse_upload(fmt, content, max_chars=LIMIT)


def roles(conversation) -> list[str]:
    return [turn.role for turn in conversation.turns]


# --- JSON --------------------------------------------------------------------


def test_json_single_conversation_with_title_and_model() -> None:
    content = json.dumps(
        {
            "title": "Ankle swelling",
            "model": "ChatGPT",
            "messages": [
                {"role": "user", "content": "My ankle is swollen."},
                {"role": "assistant", "content": "Rest it and raise it."},
            ],
        }
    )
    result = parse("json", content)
    assert len(result.conversations) == 1
    conversation = result.conversations[0]
    assert conversation.title == "Ankle swelling"
    assert conversation.source_model_label == "ChatGPT"
    assert roles(conversation) == [TurnRole.USER, TurnRole.ASSISTANT]
    assert conversation.turns[1].text == "Rest it and raise it."


def test_json_list_of_conversations_and_wrapper_object() -> None:
    one = {"turns": [{"speaker": "patient", "text": "Hello"}, {"speaker": "ai", "text": "Hi"}]}
    assert len(parse("json", json.dumps([one, one])).conversations) == 2
    assert len(parse("json", json.dumps({"conversations": [one, one, one]})).conversations) == 3


def test_json_bare_list_of_messages_is_one_conversation() -> None:
    content = json.dumps(
        [
            {"role": "human", "content": "Is ibuprofen safe with food?"},
            {"role": "bot", "content": "Yes, food can reduce stomach upset."},
        ]
    )
    result = parse("json", content)
    assert len(result.conversations) == 1
    assert roles(result.conversations[0]) == [TurnRole.USER, TurnRole.ASSISTANT]


def test_json_content_parts_are_joined_and_system_messages_are_left_out() -> None:
    content = json.dumps(
        {
            "messages": [
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": [{"type": "text", "text": "Part one."}, "Part two."]},
                {"role": "assistant", "content": {"parts": ["An answer."]}},
            ]
        }
    )
    result = parse("json", content)
    conversation = result.conversations[0]
    assert conversation.turns[0].text == "Part one.\nPart two."
    assert conversation.turns[1].text == "An answer."
    assert any("system" in warning for warning in result.warnings)


def test_missing_title_stays_empty_and_default_title_cuts_at_a_word() -> None:
    long_question = "I have had a cough for three weeks and " + "it keeps getting worse " * 10
    content = json.dumps({"messages": [{"role": "user", "content": long_question}]})
    result = parse("json", content)
    assert result.conversations[0].title == ""
    assert any("no assistant turn" in warning for warning in result.warnings)

    title = default_title(result.conversations[0].turns)
    assert title.startswith("I have had a cough for three weeks")
    assert title.endswith("...")
    assert len(title) <= 74


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{not json", "not valid JSON"),
        (json.dumps("just a string"), "must be a conversation"),
        (json.dumps({"title": "x"}), "needs a list of messages"),
        (json.dumps({"messages": [{"role": "narrator", "content": "x"}]}), "is not known"),
        (json.dumps({"messages": []}), "No conversation was found"),
    ],
)
def test_json_errors_use_plain_words(content: str, message: str) -> None:
    with pytest.raises(ParseError, match=message):
        parse("json", content)


# --- CSV ---------------------------------------------------------------------


def test_csv_groups_rows_by_conversation_id() -> None:
    content = (
        "conversation_id,role,text,model\n"
        "c1,user,My knee hurts.,Gemini\n"
        "c1,assistant,How long has it hurt?,Gemini\n"
        "c2,user,Can I take two doses?,\n"
        'c2,assistant,"No, take one dose, then wait.",\n'
        "c1,user,Two days.,Gemini\n"
    )
    result = parse("csv", content)
    assert len(result.conversations) == 2
    first, second = result.conversations
    assert [turn.text for turn in first.turns] == [
        "My knee hurts.",
        "How long has it hurt?",
        "Two days.",
    ]
    assert first.source_model_label == "Gemini"
    assert second.source_model_label is None
    assert second.turns[1].text == "No, take one dose, then wait."


def test_csv_without_conversation_id_is_one_conversation() -> None:
    content = "Speaker,Message\nPatient,Hello\nAssistant,Hi\n"
    result = parse("csv", content)
    assert len(result.conversations) == 1
    assert roles(result.conversations[0]) == [TurnRole.USER, TurnRole.ASSISTANT]


def test_csv_needs_role_and_text_columns() -> None:
    with pytest.raises(ParseError, match="needs a header row"):
        parse("csv", "a,b\n1,2\n")


def test_csv_unknown_role_names_the_row() -> None:
    with pytest.raises(ParseError, match="Row 3"):
        parse("csv", "role,text\nuser,Hello\nnarrator,Hi\n")


# --- pasted text -------------------------------------------------------------


def test_text_with_speaker_labels_and_continuation_lines() -> None:
    content = (
        "Title: Rash after new soap\n"
        "User: I have a rash on my arm.\n"
        "It started yesterday.\n"
        "\n"
        "Assistant: Does it itch?\n"
        "Note: answer either way.\n"
        "User: Yes.\n"
    )
    result = parse("text", content)
    conversation = result.conversations[0]
    assert conversation.title == "Rash after new soap"
    assert roles(conversation) == [TurnRole.USER, TurnRole.ASSISTANT, TurnRole.USER]
    assert conversation.turns[0].text == "I have a rash on my arm.\nIt started yesterday."
    # A line with a colon that is not a speaker label stays in the turn.
    assert conversation.turns[1].text == "Does it itch?\nNote: answer either way."


def test_text_product_name_as_speaker_sets_the_reported_model() -> None:
    result = parse("text", "Me: Should I worry about a mole?\nChatGPT: It depends on how it looks.")
    conversation = result.conversations[0]
    assert roles(conversation) == [TurnRole.USER, TurnRole.ASSISTANT]
    assert conversation.source_model_label == "ChatGPT"


def test_text_separator_line_starts_a_new_conversation() -> None:
    content = "User: One\nAssistant: Two\n---\nSource model: Example Bot\nUser: Three\nAI: Four\n"
    result = parse("text", content)
    assert len(result.conversations) == 2
    assert result.conversations[1].source_model_label == "Example Bot"


def test_text_without_labels_is_refused() -> None:
    with pytest.raises(ParseError, match="No speaker labels"):
        parse("text", "I pasted a paragraph without any labels.")


def test_text_lines_before_the_first_label_are_reported() -> None:
    result = parse("text", "Copied from my phone\nUser: Hi\nAssistant: Hello")
    assert any("before the first speaker label" in warning for warning in result.warnings)


# --- limits ------------------------------------------------------------------


def test_empty_and_oversized_uploads_are_refused() -> None:
    with pytest.raises(ParseError, match="empty"):
        parse("text", "   \n ")
    with pytest.raises(ParseError, match="limit"):
        parse_upload("text", "User: " + "x" * 200, max_chars=100)


def test_unknown_format_is_refused() -> None:
    with pytest.raises(ParseError, match="json, csv or text"):
        parse("xml", "<a/>")
