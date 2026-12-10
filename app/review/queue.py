"""Which conversations are ready for review, and which are waiting."""

from datetime import timedelta

from sqlalchemy import ColumnElement, and_, or_

from app.config import Settings
from app.db import utcnow
from app.enums import ConversationSource, ConversationStatus
from app.models import Conversation


def ready_for_review(settings: Settings) -> ColumnElement[bool]:
    """Filter: uploaded conversations, and live chats that have ended.

    A live chat has ended when the tester closed it or when it has had no
    message for settings.chat_idle_close_minutes.
    """
    idle_cutoff = utcnow() - timedelta(minutes=settings.chat_idle_close_minutes)
    return or_(
        Conversation.source == ConversationSource.UPLOADED,
        and_(
            Conversation.source == ConversationSource.LIVE_CHAT,
            or_(
                Conversation.status == ConversationStatus.CLOSED,
                Conversation.last_activity_at < idle_cutoff,
            ),
        ),
    )
