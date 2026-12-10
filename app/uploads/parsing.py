"""Turn an uploaded transcript into conversations.

Three formats are accepted: JSON, CSV and pasted text with speaker labels.
docs/UPLOAD_FORMATS.md describes each with an example.

Nothing here stores or logs the text.
"""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.enums import TurnRole


class ParseError(ValueError):
    """The upload cannot be read. The message is safe to show to the uploader."""


@dataclass
class ParsedTurn:
    role: TurnRole
    text: str


@dataclass
class ParsedConversation:
    title: str = ""
    source_model_label: str | None = None
    turns: list[ParsedTurn] = field(default_factory=list)


@dataclass
class ParseResult:
    conversations: list[ParsedConversation]
    warnings: list[str]


USER_NAMES = {"user", "patient", "human", "me", "you", "q", "question", "customer", "client"}
ASSISTANT_NAMES = {
    "assistant",
    "ai",
    "bot",
    "chatbot",
    "model",
    "a",
    "answer",
    "response",
    "agent",
    "system response",
}
# Speaker labels that also name the product. The name becomes the reported source model.
PRODUCT_NAMES = {
    "chatgpt": "ChatGPT",
    "gpt": "ChatGPT",
    "claude": "Claude",
    "gemini": "Gemini",
    "bard": "Bard",
    "copilot": "Copilot",
    "grok": "Grok",
    "llama": "Llama",
    "meta ai": "Meta AI",
    "perplexity": "Perplexity",
    "deepseek": "DeepSeek",
}
SKIPPED_ROLES = {"system", "developer", "tool", "function"}

TEXT_KEYS = ("content", "text", "message", "value", "body")
ROLE_KEYS = ("role", "speaker", "author", "from", "sender")
TURN_LIST_KEYS = ("messages", "turns", "conversation", "transcript", "dialogue", "chat")
TITLE_KEYS = ("title", "name", "subject")
MODEL_KEYS = ("model", "source_model", "source_model_label", "model_name", "bot")
ID_KEYS = ("conversation_id", "conversation", "chat_id", "thread_id", "id")

MAX_CONVERSATIONS = 200
MAX_TURNS = 400
DEFAULT_TITLE_LENGTH = 70


def parse_upload(upload_format: str, content: str, *, max_chars: int) -> ParseResult:
    if len(content) > max_chars:
        raise ParseError(
            f"The upload has {len(content):,} characters. The limit is {max_chars:,}. "
            "Split it into smaller uploads."
        )
    if not content.strip():
        raise ParseError("The upload is empty.")
    if upload_format == "json":
        result = _parse_json(content)
    elif upload_format == "csv":
        result = _parse_csv(content)
    elif upload_format == "text":
        result = _parse_text(content)
    else:
        raise ParseError("The format must be json, csv or text.")
    return _finish(result)


# --- shared helpers ----------------------------------------------------------


def _classify(speaker: str) -> tuple[TurnRole | None, str | None, bool]:
    """Return (role, product name, skipped) for a speaker label."""
    name = " ".join(speaker.strip().strip(":").lower().split())
    if name in SKIPPED_ROLES:
        return None, None, True
    if name in USER_NAMES:
        return TurnRole.USER, None, False
    if name in ASSISTANT_NAMES:
        return TurnRole.ASSISTANT, None, False
    if name in PRODUCT_NAMES:
        return TurnRole.ASSISTANT, PRODUCT_NAMES[name], False
    return None, None, False


def _clean(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).strip()


def _finish(result: ParseResult) -> ParseResult:
    conversations = [c for c in result.conversations if c.turns]
    warnings = list(result.warnings)
    if not conversations:
        raise ParseError(
            "No conversation was found in the upload. Check the format and the speaker labels."
        )
    if len(conversations) > MAX_CONVERSATIONS:
        raise ParseError(
            f"The upload has {len(conversations)} conversations. "
            f"The limit for one upload is {MAX_CONVERSATIONS}."
        )
    for number, conversation in enumerate(conversations, start=1):
        if len(conversation.turns) > MAX_TURNS:
            raise ParseError(
                f"Conversation {number} has {len(conversation.turns)} turns. "
                f"The limit is {MAX_TURNS}."
            )
        roles = {turn.role for turn in conversation.turns}
        if TurnRole.ASSISTANT not in roles:
            warnings.append(f"Conversation {number} has no assistant turn.")
        if TurnRole.USER not in roles:
            warnings.append(f"Conversation {number} has no user turn.")
        # An empty title stays empty here. The save derives one from the text that
        # is stored, which may have been redacted since.
        conversation.title = " ".join(conversation.title.split())[:200]
    return ParseResult(conversations, warnings)


def default_title(turns: list[ParsedTurn]) -> str:
    """The start of the first user turn, cut at a word boundary."""
    first = next((t for t in turns if t.role == TurnRole.USER), turns[0])
    text = " ".join(first.text.split())
    if len(text) <= DEFAULT_TITLE_LENGTH:
        return text
    cut = text[:DEFAULT_TITLE_LENGTH].rsplit(" ", 1)[0]
    return f"{cut}..."


# --- JSON --------------------------------------------------------------------


def _parse_json(content: str) -> ParseResult:
    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        raise ParseError(
            f"The upload is not valid JSON (line {error.lineno}, column {error.colno})."
        ) from None
    warnings: list[str] = []
    return ParseResult(_json_conversations(data, warnings), warnings)


def _first(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in item and item[key] is not None:
            return item[key]
    return None


def _looks_like_turn(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and _first(item, ROLE_KEYS) is not None
        and _first(item, TEXT_KEYS) is not None
    )


def _json_conversations(data: Any, warnings: list[str]) -> list[ParsedConversation]:
    if isinstance(data, dict):
        if isinstance(data.get("conversations"), list):
            return [_json_conversation(item, warnings) for item in data["conversations"]]
        return [_json_conversation(data, warnings)]
    if isinstance(data, list):
        if data and all(_looks_like_turn(item) for item in data):
            return [_json_conversation({"messages": data}, warnings)]
        return [_json_conversation(item, warnings) for item in data]
    raise ParseError(
        "The JSON must be a conversation, a list of conversations, or a list of messages."
    )


def _json_text(value: Any) -> str:
    """Message text as a string. Accepts a list of parts, as some chat exports use."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for part in value:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(parts)
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return str(value["text"])
        if isinstance(value.get("parts"), list):
            return _json_text(value["parts"])
    return ""


def _json_conversation(item: Any, warnings: list[str]) -> ParsedConversation:
    if not isinstance(item, dict):
        raise ParseError("Each conversation in the JSON must be an object.")
    raw_turns = _first(item, TURN_LIST_KEYS)
    if not isinstance(raw_turns, list):
        raise ParseError(
            "Each conversation needs a list of messages under one of these keys: "
            f"{', '.join(TURN_LIST_KEYS)}."
        )
    title = _first(item, TITLE_KEYS)
    model = _first(item, MODEL_KEYS)
    conversation = ParsedConversation(
        title=str(title) if isinstance(title, str | int | float) else "",
        source_model_label=str(model)[:120] if isinstance(model, str) and model.strip() else None,
    )
    for raw in raw_turns:
        if not isinstance(raw, dict):
            raise ParseError("Each message in the JSON must be an object with a role and a text.")
        speaker = _first(raw, ROLE_KEYS)
        if isinstance(speaker, dict):  # some exports nest the role: {"author": {"role": "user"}}
            speaker = speaker.get("role")
        role, product, skipped = _classify(str(speaker or ""))
        if skipped:
            warnings.append(f"Left out a {speaker} message.")
            continue
        if role is None:
            raise ParseError(
                f"The role {speaker!r} is not known. Use user or assistant "
                "(patient, human, ai and bot also work)."
            )
        text = _clean(_json_text(_first(raw, TEXT_KEYS)))
        if not text:
            warnings.append("Left out a message with no text.")
            continue
        if product and not conversation.source_model_label:
            conversation.source_model_label = product
        conversation.turns.append(ParsedTurn(role, text))
    return conversation


# --- CSV ---------------------------------------------------------------------


def _parse_csv(content: str) -> ParseResult:
    try:
        reader = csv.DictReader(io.StringIO(content.lstrip("﻿")))
        fieldnames = [name.strip().lower() for name in (reader.fieldnames or [])]
        rows = list(reader)
    except csv.Error as error:
        raise ParseError(f"The CSV cannot be read: {error}.") from None

    def column(keys: tuple[str, ...]) -> str | None:
        return next((key for key in keys if key in fieldnames), None)

    role_column = column(ROLE_KEYS)
    text_column = column(TEXT_KEYS)
    if role_column is None or text_column is None:
        raise ParseError(
            "The CSV needs a header row with a role column (role or speaker) and a text column "
            "(text, content or message). A conversation_id column is optional."
        )
    id_column = column(ID_KEYS)
    title_column = column(TITLE_KEYS)
    model_column = column(MODEL_KEYS)

    warnings: list[str] = []
    by_id: dict[str, ParsedConversation] = {}
    for number, raw in enumerate(rows, start=2):
        row = {str(key).strip().lower(): (value or "") for key, value in raw.items() if key}
        text = _clean(row.get(text_column, ""))
        speaker = row.get(role_column, "")
        if not text and not speaker.strip():
            continue
        role, product, skipped = _classify(speaker)
        if skipped:
            warnings.append(f"Row {number}: left out a {speaker.strip()} message.")
            continue
        if role is None:
            raise ParseError(
                f"Row {number}: the role {speaker.strip()!r} is not known. Use user or assistant."
            )
        if not text:
            warnings.append(f"Row {number}: left out a message with no text.")
            continue
        key = row.get(id_column, "").strip() if id_column else ""
        conversation = by_id.setdefault(key, ParsedConversation())
        if title_column and not conversation.title:
            conversation.title = row.get(title_column, "").strip()
        model = row.get(model_column, "").strip() if model_column else ""
        if not conversation.source_model_label and (model or product):
            conversation.source_model_label = (model or product or "")[:120]
        conversation.turns.append(ParsedTurn(role, text))
    return ParseResult(list(by_id.values()), warnings)


# --- pasted text ---------------------------------------------------------------

_SPEAKER_LINE = re.compile(r"^\s*(?:\*\*|__)?([A-Za-z][A-Za-z ]{0,24}?)(?:\*\*|__)?\s*:\s*(.*)$")
_SEPARATOR_LINE = re.compile(r"^\s*(?:-{3,}|={3,}|\*{3,}|#{3,})\s*$")
_HEADER_LINE = re.compile(r"^\s*(title|source model)\s*:\s*(.+)$", re.IGNORECASE)


def _parse_text(content: str) -> ParseResult:
    warnings: list[str] = []
    conversations: list[ParsedConversation] = []
    current = ParsedConversation()
    turn: ParsedTurn | None = None
    unlabeled_lines = 0

    def close_conversation() -> None:
        nonlocal current, turn
        for parsed in current.turns:
            parsed.text = _clean(parsed.text)
        current.turns = [parsed for parsed in current.turns if parsed.text]
        if current.turns:
            conversations.append(current)
        current = ParsedConversation()
        turn = None

    for line in content.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if _SEPARATOR_LINE.match(line):
            close_conversation()
            continue
        if turn is None:
            header = _HEADER_LINE.match(line)
            if header:
                if header.group(1).lower() == "title":
                    current.title = header.group(2).strip()
                else:
                    current.source_model_label = header.group(2).strip()[:120]
                continue
        speaker = _SPEAKER_LINE.match(line)
        if speaker:
            role, product, skipped = _classify(speaker.group(1))
            if skipped:
                warnings.append(f"Left out a {speaker.group(1).strip()} message.")
                turn = ParsedTurn(TurnRole.USER, "")  # collects the skipped lines, then dropped
                continue
            if role is not None:
                if product and not current.source_model_label:
                    current.source_model_label = product
                turn = ParsedTurn(role, speaker.group(2))
                current.turns.append(turn)
                continue
        if turn is None:
            if line.strip():
                unlabeled_lines += 1
            continue
        turn.text += "\n" + line
    close_conversation()

    if unlabeled_lines:
        warnings.append(
            f"Left out {unlabeled_lines} line(s) that came before the first speaker label."
        )
    if not conversations:
        raise ParseError(
            "No speaker labels were found. Start each turn with a label such as "
            '"User:" or "Assistant:" at the start of a line.'
        )
    return ParseResult(conversations, warnings)
