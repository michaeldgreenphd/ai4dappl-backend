"""Live chat for testers.

Every route returns public schemas: no model name, no provider, no latency
and no token counts. A user sees only their own chats here. The safety layer
lives in app/chat/service.py; these routes do not call a provider.
"""

from collections.abc import AsyncIterable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.chat.consent import ConsentRequiredError, load_consent_document, require_chat_consent
from app.chat.rotation import NoActiveModelError
from app.chat.service import (
    AcceptedMessage,
    AnswerPendingError,
    NoSystemPromptError,
    accept_message,
    close_if_idle,
    start_conversation,
    stream_answer,
)
from app.config import Settings
from app.enums import ConversationSource, ConversationStatus
from app.models import Consent, Conversation, User
from app.safety.deps import Rules
from app.schemas.public import (
    ChatEvent,
    ChatList,
    ChatMessageIn,
    ChatSummary,
    ConversationPublic,
)
from app.serializers import conversation_public

router = APIRouter(tags=["chat"])

CONSENT_NEEDED = "Read the consent text and agree to research use before you use the chat."
CHAT_UNAVAILABLE = "The chat is not available right now. An admin has to activate a model."
ENDED = "This conversation has ended. Start a new one."


def chat_consent(db: DbSession, settings: AppSettings, user: CurrentUser) -> Consent:
    """Hard rule: no chat without a recorded consent for the current consent
    version that allows research use. Every chat route that reads or writes a
    message depends on this."""
    document = load_consent_document(settings.consent_dir)
    try:
        return require_chat_consent(db, user, document.version)
    except ConsentRequiredError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, CONSENT_NEEDED) from None


ChatConsent = Annotated[Consent, Depends(chat_consent)]


def _own_chat(db: DbSession, settings: Settings, user: User, conversation_id: int) -> Conversation:
    conversation = db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.created_by_id == user.id,
            Conversation.source == ConversationSource.LIVE_CHAT,
        )
    )
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This conversation does not exist.")
    close_if_idle(db, settings, conversation)
    return conversation


@router.get("/chat/conversations", response_model=ChatList, summary="Your chats")
def list_chats(db: DbSession, settings: AppSettings, user: CurrentUser) -> ChatList:
    """The signed-in user's own live chats that have at least one message,
    newest first."""
    rows = db.scalars(
        select(Conversation)
        .where(
            Conversation.created_by_id == user.id,
            Conversation.source == ConversationSource.LIVE_CHAT,
        )
        .options(selectinload(Conversation.turns))
        .order_by(Conversation.last_activity_at.desc(), Conversation.id.desc())
        .limit(100)
    ).all()
    items = []
    for row in rows:
        close_if_idle(db, settings, row)
        if row.turns:
            items.append(
                ChatSummary(
                    id=row.id,
                    title=row.title,
                    status=ConversationStatus(row.status),
                    created_at=row.created_at,
                    last_activity_at=row.last_activity_at,
                    turn_count=len(row.turns),
                )
            )
    return ChatList(items=items)


@router.post(
    "/chat/conversations",
    response_model=ConversationPublic,
    status_code=status.HTTP_201_CREATED,
    summary="Start a chat",
)
def start_chat(
    request: Request, db: DbSession, rules: Rules, user: CurrentUser, consent: ChatConsent
) -> ConversationPublic:
    """Start a live chat. The rotation assigns one model to it. The response
    does not say which."""
    try:
        conversation = start_conversation(
            db, user, consent, request.app.state.providers, request.app.state.rng
        )
    except (NoActiveModelError, NoSystemPromptError):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, CHAT_UNAVAILABLE) from None
    return conversation_public(conversation, rules, mask_user_text=False)


@router.get(
    "/chat/conversations/{conversation_id}",
    response_model=ConversationPublic,
    summary="One of your chats",
)
def get_chat(
    conversation_id: int,
    db: DbSession,
    settings: AppSettings,
    rules: Rules,
    user: CurrentUser,
    consent: ChatConsent,
) -> ConversationPublic:
    conversation = _own_chat(db, settings, user, conversation_id)
    return conversation_public(conversation, rules, mask_user_text=False)


def accepted_message(
    conversation_id: int,
    body: ChatMessageIn,
    db: DbSession,
    settings: AppSettings,
    rules: Rules,
    user: CurrentUser,
    consent: ChatConsent,
) -> AcceptedMessage:
    """Everything that can refuse a message runs here, before the stream
    starts, so that a refusal has a normal status code. Then the user turn is
    stored and the red-flag check runs on it."""
    conversation = _own_chat(db, settings, user, conversation_id)
    if conversation.status != ConversationStatus.OPEN:
        raise HTTPException(status.HTTP_409_CONFLICT, ENDED)
    text = body.text.strip()
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Write a message first.")
    if len(text) > settings.max_message_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The message has {len(text):,} characters. The limit is "
            f"{settings.max_message_chars:,}.",
        )
    if len(conversation.turns) >= settings.max_chat_turns:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This conversation has reached its length limit. Start a new one.",
        )
    try:
        return accept_message(db, conversation, text, rules)
    except (AnswerPendingError, IntegrityError):
        # 429 and not 409: on this route 409 means that the conversation takes
        # no further message at all. This refusal ends when the answer is stored.
        db.rollback()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Wait for the answer before you send another message.",
        ) from None


@router.post(
    "/chat/conversations/{conversation_id}/messages",
    response_class=EventSourceResponse,
    summary="Send a message and stream the answer",
)
async def send_message(
    request: Request,
    rules: Rules,
    accepted: Annotated[AcceptedMessage, Depends(accepted_message)],
) -> AsyncIterable[ChatEvent]:
    """An event stream. Each event's data is one JSON object with a `type`:

    - `user_turn`: the stored message.
    - `red_flag`: emergency guidance, sent before any text from the model when
      the red-flag check matched the message.
    - `delta`: the next piece of the answer.
    - `done`: the stored answer. Its text replaces the deltas.
    - `error`: the model call failed. The message and any guidance are kept.
    """
    async for event in stream_answer(
        request.app.state.session_factory, request.app.state.providers, rules, accepted
    ):
        yield event


@router.post(
    "/chat/conversations/{conversation_id}/end",
    response_model=ConversationPublic,
    summary="End a chat",
)
def end_chat(
    conversation_id: int, db: DbSession, settings: AppSettings, rules: Rules, user: CurrentUser
) -> ConversationPublic:
    """Close the chat. A closed chat takes no further message and enters the
    review queue. Ending needs no consent, so that a user who withdrew it can
    still close a chat."""
    conversation = _own_chat(db, settings, user, conversation_id)
    if conversation.status == ConversationStatus.OPEN:
        conversation.status = ConversationStatus.CLOSED
        db.commit()
    return conversation_public(conversation, rules, mask_user_text=False)
