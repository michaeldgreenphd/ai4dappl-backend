"""The chat service: the one path from a user message to a model.

No route calls a provider adapter directly (AGENTS.md, safety layer rules).
For every message the order is:

1. The route checks the consent and that the conversation is open.
2. accept_message stores the user turn and runs the red-flag check on it. The
   hits are stored before any model call, so they exist when the call fails.
   It also marks the conversation as waiting for an answer. A conversation
   that waits takes no further message, so two answers are never written at
   the same time.
3. stream_answer sends the user turn and, on a hit, the emergency guidance.
   Only then does it call the adapter of the conversation's model, with the
   system prompt version that the conversation recorded. It masks model
   identity in the text that it streams and stores the unmasked answer.
"""

import logging
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import CursorResult, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.chat.rotation import assign_model
from app.config import Settings
from app.db import utcnow
from app.enums import ConversationSource, ConversationStatus, PhiStatus, TurnRole
from app.models import Consent, Conversation, SystemPrompt, Turn, User
from app.providers.base import ChatMessage, ChatRequest, Finished, ProviderError, TextDelta
from app.providers.registry import ProviderRegistry
from app.safety.hits import record_red_flag_hits
from app.safety.identity import StreamMasker
from app.safety.red_flags import RedFlagRules
from app.schemas.public import (
    ChatEvent,
    ChatEventDelta,
    ChatEventDone,
    ChatEventError,
    ChatEventRedFlag,
    ChatEventUserTurn,
    EmergencyGuidance,
    TurnPublic,
)
from app.serializers import turn_public
from app.uploads.parsing import DEFAULT_TITLE_LENGTH

logger = logging.getLogger("afp.chat")

# Shown to the tester when the model call fails. It names no model and no provider.
FAILURE_MESSAGE = (
    "The assistant could not answer this message. Your message was saved. "
    "You can send it again or start a new conversation."
)
CUT_OFF_MESSAGE = "The answer stopped before it was complete."

# stop_reason values that the chat service sets itself.
STOP_ERROR = "error"
STOP_INTERRUPTED = "interrupted"

# How long a conversation waits for an answer at most. stream_answer ends the
# wait when the answer is stored, fails or is stopped. This limit ends a wait
# that nothing ended, for example after the server stopped in the middle of an
# answer. It is longer than the time limit of one provider request.
ANSWER_WAIT = timedelta(minutes=5)


class AnswerPendingError(Exception):
    """The answer to an earlier message of this conversation is still being written."""


class NoSystemPromptError(Exception):
    """No system prompt version is active."""


def active_system_prompt(db: Session) -> SystemPrompt:
    prompt = db.scalar(
        select(SystemPrompt)
        .where(SystemPrompt.is_active)
        .order_by(SystemPrompt.version.desc())
        .limit(1)
    )
    if prompt is None:
        raise NoSystemPromptError
    return prompt


def start_conversation(
    db: Session,
    user: User,
    consent: Consent,
    providers: ProviderRegistry,
    rng: random.Random,
) -> Conversation:
    """Create a live chat. The caller has checked the consent.

    The conversation records the consent, the active system prompt version and
    the model that the rotation drew. Raises NoSystemPromptError or
    NoActiveModelError, and then stores nothing.
    """
    prompt = active_system_prompt(db)
    conversation = Conversation(
        source=ConversationSource.LIVE_CHAT,
        title="",
        created_by_id=user.id,
        system_prompt_id=prompt.id,
        consent_id=consent.id,
        phi_status=PhiStatus.NOT_APPLICABLE,
        status=ConversationStatus.OPEN,
    )
    db.add(conversation)
    db.flush()
    try:
        assign_model(
            db, conversation, rng, usable=lambda config: providers.unusable_reason(config) is None
        )
    except Exception:
        db.rollback()
        raise
    db.commit()
    return conversation


def close_if_idle(db: Session, settings: Settings, conversation: Conversation) -> None:
    """Close a live chat that has had no message for the idle limit. Such a chat
    is already in the review queue, so it must not change any more."""
    if conversation.status != ConversationStatus.OPEN:
        return
    cutoff = utcnow() - timedelta(minutes=settings.chat_idle_close_minutes)
    if conversation.last_activity_at < cutoff:
        conversation.status = ConversationStatus.CLOSED
        db.commit()


@dataclass(frozen=True)
class AcceptedMessage:
    conversation_id: int
    user_turn: TurnPublic
    guidance: list[EmergencyGuidance]


def _title_from(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= DEFAULT_TITLE_LENGTH:
        return flat
    return f"{flat[:DEFAULT_TITLE_LENGTH].rsplit(' ', 1)[0]}..."


def _start_answer_wait(db: Session, conversation_id: int) -> bool:
    """Mark the conversation as waiting for an answer. False when it already waits.

    This is one UPDATE with the condition in it, so of two requests that arrive
    together only one gets the wait.
    """
    now = utcnow()
    result = db.execute(
        update(Conversation)
        .where(
            Conversation.id == conversation_id,
            or_(
                Conversation.answer_started_at.is_(None),
                Conversation.answer_started_at < now - ANSWER_WAIT,
            ),
        )
        .values(answer_started_at=now)
        .execution_options(synchronize_session=False)
    )
    assert isinstance(result, CursorResult)
    return result.rowcount == 1


def _end_answer_wait(session_factory: sessionmaker[Session], conversation_id: int) -> None:
    """The conversation takes the next message again. Safe to call twice."""
    try:
        with session_factory() as db:
            db.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(answer_started_at=None)
            )
            db.commit()
    except Exception:
        # The wait then ends by its time limit (ANSWER_WAIT).
        logger.exception("chat: could not end the wait of conversation %s", conversation_id)


def accept_message(
    db: Session, conversation: Conversation, text: str, rules: RedFlagRules
) -> AcceptedMessage:
    """Store the user turn and run the red-flag check on it.

    This runs before the model call and commits, so the turn and its hits are
    kept whatever happens to the call. It raises AnswerPendingError, and stores
    nothing, while the answer to an earlier message is still being written.
    The caller passes the result to stream_answer, which ends the wait.
    """
    if not _start_answer_wait(db, conversation.id):
        raise AnswerPendingError
    # Another request may have added turns since this one read the conversation.
    db.expire(conversation, ["turns"])
    turn = Turn(index=len(conversation.turns), role=TurnRole.USER, text=text.strip())
    conversation.turns.append(turn)
    db.flush()
    record_red_flag_hits(db, turn, rules)
    if not conversation.title:
        conversation.title = _title_from(turn.text)
    conversation.last_activity_at = utcnow()
    db.commit()
    db.refresh(turn)
    # The tester reads back their own message, so its text is not masked.
    public = turn_public(turn, rules, mask_user_text=False)
    return AcceptedMessage(conversation.id, public, list(public.red_flags))


def build_history(conversation: Conversation) -> tuple[ChatMessage, ...]:
    """The turns as the model receives them. Empty answers are left out, and
    neighboring turns of one speaker are joined, because some providers reject
    an empty message or two messages in a row from one speaker."""
    messages: list[ChatMessage] = []
    for turn in conversation.turns:
        text = turn.text.strip()
        if not text:
            continue
        is_user = turn.role == TurnRole.USER
        if messages and (messages[-1].role == "user") == is_user:
            messages[-1] = ChatMessage(messages[-1].role, f"{messages[-1].text}\n\n{text}")
        else:
            messages.append(ChatMessage("user" if is_user else "assistant", text))
    return tuple(messages)


def _store_answer(
    db: Session,
    conversation: Conversation,
    text: str,
    finished: Finished | None,
    latency_ms: int,
    stop_reason: str | None,
) -> Turn:
    # The conversation was read when the answer started. Read its turns again,
    # so that the index is free even if the wait had run out and a message came in.
    db.expire(conversation, ["turns"])
    turn = Turn(
        index=len(conversation.turns),
        role=TurnRole.ASSISTANT,
        text=text,
        model_config_id=conversation.model_config_id,
        served_model=finished.served_model if finished else None,
        latency_ms=latency_ms,
        input_tokens=finished.input_tokens if finished else None,
        output_tokens=finished.output_tokens if finished else None,
        stop_reason=stop_reason,
    )
    conversation.turns.append(turn)
    conversation.last_activity_at = utcnow()
    # The wait ends in the same commit that stores the answer.
    conversation.answer_started_at = None
    db.commit()
    db.refresh(turn)
    return turn


async def stream_answer(
    session_factory: sessionmaker[Session],
    providers: ProviderRegistry,
    rules: RedFlagRules,
    accepted: AcceptedMessage,
) -> AsyncIterator[ChatEvent]:
    """Yield the events of one answer.

    Order: user_turn, then red_flag when the red-flag check matched, then the
    deltas, then done (and error when the call failed). The emergency guidance
    therefore reaches the tester before any text from the model, and it is sent
    even when the model call fails.

    accept_message marked the conversation as waiting for this answer. The wait
    ends when this generator ends, whichever way it ends.
    """
    try:
        yield ChatEventUserTurn(turn=accepted.user_turn)
        if accepted.guidance:
            yield ChatEventRedFlag(items=accepted.guidance)

        with session_factory() as db:
            conversation = db.get(Conversation, accepted.conversation_id)
            if conversation is None or conversation.assigned_model is None:
                logger.error("chat: conversation %s has no model", accepted.conversation_id)
                yield ChatEventError(message=FAILURE_MESSAGE)
                return
            prompt = conversation.system_prompt or active_system_prompt(db)
            config = conversation.assigned_model
            request = ChatRequest(
                model_name=config.model_name,
                system=prompt.text,
                messages=build_history(conversation),
                params=dict(config.params or {}),
            )

            masker = StreamMasker()
            parts: list[str] = []
            finished: Finished | None = None
            failed = False
            stored = False
            started = time.monotonic()

            def elapsed_ms() -> int:
                return int((time.monotonic() - started) * 1000)

            try:
                try:
                    adapter = providers.adapter_for(config)
                    async for event in adapter.stream(request):
                        if isinstance(event, TextDelta):
                            parts.append(event.text)
                            visible = masker.feed(event.text)
                            if visible:
                                yield ChatEventDelta(text=visible)
                        else:
                            finished = event
                except ProviderError as error:
                    # The message may name the provider. It goes to the server log only.
                    logger.warning("chat: model call failed for config %s: %s", config.id, error)
                    failed = True
                except Exception:
                    # An unexpected error in an adapter must not reach the tester either.
                    logger.exception("chat: unexpected error for config %s", config.id)
                    failed = True

                if failed and not parts:
                    yield ChatEventError(message=FAILURE_MESSAGE)
                    return
                tail = masker.finish()
                if tail:
                    yield ChatEventDelta(text=tail)
                turn = _store_answer(
                    db,
                    conversation,
                    "".join(parts),
                    finished,
                    elapsed_ms(),
                    STOP_ERROR if failed else (finished.stop_reason if finished else None),
                )
                stored = True
                # The tester reads their own chat: a model name is replaced, and
                # the assistant's own name stays, as in the pieces sent before.
                yield ChatEventDone(turn=turn_public(turn, rules, mask_user_text=False))
                if failed:
                    yield ChatEventError(message=CUT_OFF_MESSAGE)
            finally:
                # The tester closed the page while the answer was arriving. Keep what
                # the model had written, so that the record matches what was shown.
                if not stored and parts and not failed:
                    _store_answer(
                        db, conversation, "".join(parts), finished, elapsed_ms(), STOP_INTERRUPTED
                    )
    finally:
        # Every way out of this generator ends the wait: the stored answer, a
        # failed call, and a tester who stops the answer or closes the page.
        # The block above has stored a stopped answer by this point.
        _end_answer_wait(session_factory, accepted.conversation_id)
