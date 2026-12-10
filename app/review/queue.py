"""Which conversations are ready for review, and which are waiting."""

from datetime import timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    ScalarSelect,
    UnaryExpression,
    and_,
    exists,
    func,
    or_,
    select,
)

from app.config import Settings
from app.db import utcnow
from app.enums import ConversationSource, ConversationStatus, TurnRole
from app.models import Conversation, RedFlagHit, Review, Turn


def ready_for_review(settings: Settings) -> ColumnElement[bool]:
    """Filter: uploaded conversations, and live chats that have ended.

    A live chat has ended when the tester closed it or when it has had no
    message for settings.chat_idle_close_minutes. A live chat without an
    assistant turn is left out, because it holds nothing to label or grade.
    """
    idle_cutoff = utcnow() - timedelta(minutes=settings.chat_idle_close_minutes)
    has_answer = exists().where(
        Turn.conversation_id == Conversation.id, Turn.role == TurnRole.ASSISTANT
    )
    return or_(
        Conversation.source == ConversationSource.UPLOADED,
        and_(
            Conversation.source == ConversationSource.LIVE_CHAT,
            has_answer,
            or_(
                Conversation.status == ConversationStatus.CLOSED,
                Conversation.last_activity_at < idle_cutoff,
            ),
        ),
    )


def review_count() -> ScalarSelect[int]:
    """Number of reviews of the conversation in the outer query."""
    return (
        select(func.count(Review.id))
        .where(Review.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )


def reviewed_by(user_id: int) -> ColumnElement[bool]:
    return exists().where(Review.conversation_id == Conversation.id, Review.reviewer_id == user_id)


def waiting_for(settings: Settings, user_id: int) -> list[ColumnElement[bool]]:
    """Filters for the conversations that this user can review now: ready,
    not reviewed by this user, and still short of reviews."""
    return [
        ready_for_review(settings),
        ~reviewed_by(user_id),
        review_count() < settings.reviews_per_conversation,
    ]


def queue_order() -> list[UnaryExpression[Any]]:
    """Conversations with a red-flag hit come first, then conversations that
    already have one review, then the oldest. Uploaded conversations and live
    chats are not separated."""
    has_hit = exists().where(RedFlagHit.conversation_id == Conversation.id)
    return [
        has_hit.desc(),
        review_count().desc(),
        Conversation.created_at.asc(),
        Conversation.id.asc(),
    ]
