from datetime import timedelta

from fastapi import APIRouter
from sqlalchemy import func, select

from app.auth.deps import AdminUser, AppSettings, DbSession
from app.db import utcnow
from app.enums import ConversationSource, ProposalStatus
from app.models import CategoryProposal, Conversation, Label, RedFlagHit, Review
from app.review.queue import ready_for_review
from app.schemas.admin import OverviewOut

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/overview", response_model=OverviewOut, summary="What needs attention")
def overview(db: DbSession, settings: AppSettings, _admin: AdminUser) -> OverviewOut:
    review_count = (
        select(func.count(Review.id))
        .where(Review.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    label_count = (
        select(func.count(Label.id))
        .where(Label.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    hit_count = (
        select(func.count(RedFlagHit.id))
        .where(RedFlagHit.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    ready = ready_for_review(settings)

    def count(*conditions: object) -> int:
        return db.scalar(select(func.count(Conversation.id)).where(*conditions)) or 0  # type: ignore[arg-type]

    week_ago = utcnow() - timedelta(days=7)
    return OverviewOut(
        awaiting_first_review=count(ready, review_count == 0),
        awaiting_second_review=(
            count(ready, review_count == 1) if settings.reviews_per_conversation > 1 else 0
        ),
        # Seed conversations are left out: the seed set has a control conversation
        # that has no labels on purpose.
        unlabeled_uploads=count(
            Conversation.source == ConversationSource.UPLOADED,
            Conversation.is_seed.is_(False),
            label_count == 0,
        ),
        red_flag_conversations_unreviewed=count(ready, hit_count > 0, review_count == 0),
        red_flag_hits_last_7_days=db.scalar(
            select(func.count(RedFlagHit.id))
            .join(Conversation, RedFlagHit.conversation_id == Conversation.id)
            .where(
                RedFlagHit.created_at >= week_ago,
                Conversation.source == ConversationSource.LIVE_CHAT,
            )
        )
        or 0,
        pending_proposals=db.scalar(
            select(func.count(CategoryProposal.id)).where(
                CategoryProposal.status == ProposalStatus.PENDING
            )
        )
        or 0,
        conversations_total=count(),
        uploaded_total=count(Conversation.source == ConversationSource.UPLOADED),
        live_chat_total=count(Conversation.source == ConversationSource.LIVE_CHAT),
    )
