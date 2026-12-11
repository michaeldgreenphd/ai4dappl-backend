"""The review queue and the grading form.

Every route here returns public schemas, to admins as well, so that review
stays blind to the model. A reviewer sees their own review and labels, never
another reviewer's.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.auth.deps import AppSettings, DbSession, LabelerUser
from app.models import Conversation, Review
from app.review.queue import queue_order, waiting_for
from app.routers.conversations import get_ready_conversation
from app.safety.deps import Rules
from app.safety.identity import mask_for_blind_reading
from app.schemas.public import ReviewDetail, ReviewIn, ReviewOut, ReviewQueue, ReviewQueueItem
from app.serializers import conversation_public, label_out, review_out

router = APIRouter(prefix="/review", tags=["review"])

TEXT_FIELDS = {"improved_answer", "notes"}
FULL_MESSAGE = (
    "This conversation already has its {count} reviews. Choose another one from the queue."
)


def _item(conversation: Conversation, user_id: int) -> ReviewQueueItem:
    mine = next((r for r in conversation.reviews if r.reviewer_id == user_id), None)
    return ReviewQueueItem(
        id=conversation.id,
        title=mask_for_blind_reading(conversation.title),
        turn_count=len(conversation.turns),
        has_red_flag=bool(conversation.red_flag_hits),
        has_other_review=any(r.reviewer_id != user_id for r in conversation.reviews),
        my_label_count=sum(1 for label in conversation.labels if label.labeler_id == user_id),
        reviewed_at=mine.updated_at if mine is not None else None,
    )


@router.get("/queue", response_model=ReviewQueue, summary="Conversations waiting for your review")
def review_queue(
    db: DbSession,
    settings: AppSettings,
    user: LabelerUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ReviewQueue:
    """Uploaded conversations and ended live chats in one list. A conversation
    leaves the list when the reader has reviewed it or when it has its two
    reviews. Conversations with a red-flag hit come first."""
    loading = (
        selectinload(Conversation.turns),
        selectinload(Conversation.labels),
        selectinload(Conversation.reviews),
        selectinload(Conversation.red_flag_hits),
    )
    conditions = waiting_for(settings, user.id)
    total = db.scalar(select(func.count(Conversation.id)).where(*conditions)) or 0
    waiting = db.scalars(
        select(Conversation)
        .where(*conditions)
        .options(*loading)
        .order_by(*queue_order())
        .limit(limit)
    ).all()
    done = db.scalars(
        select(Conversation)
        .join(Review, Review.conversation_id == Conversation.id)
        .where(Review.reviewer_id == user.id)
        .options(*loading)
        .order_by(Review.updated_at.desc(), Review.id.desc())
        .limit(limit)
    ).all()
    return ReviewQueue(
        waiting=[_item(row, user.id) for row in waiting],
        waiting_total=total,
        done=[_item(row, user.id) for row in done],
        reviews_per_conversation=settings.reviews_per_conversation,
    )


def _open_for(conversation: Conversation, user_id: int, needed: int) -> bool:
    if any(review.reviewer_id == user_id for review in conversation.reviews):
        return True
    return len(conversation.reviews) < needed


@router.get(
    "/conversations/{conversation_id}",
    response_model=ReviewDetail,
    summary="A conversation with your review and your labels",
)
def review_detail(
    conversation_id: int, db: DbSession, settings: AppSettings, rules: Rules, user: LabelerUser
) -> ReviewDetail:
    conversation = get_ready_conversation(db, settings, conversation_id)
    mine = next((r for r in conversation.reviews if r.reviewer_id == user.id), None)
    return ReviewDetail(
        conversation=conversation_public(conversation, rules),
        review=review_out(mine) if mine is not None else None,
        labels=[
            label_out(label)
            for label in sorted(conversation.labels, key=lambda item: item.id)
            if label.labeler_id == user.id
        ],
        open_for_review=_open_for(conversation, user.id, settings.reviews_per_conversation),
    )


@router.put(
    "/conversations/{conversation_id}",
    response_model=ReviewOut,
    summary="Save your review",
)
def save_review(
    conversation_id: int, body: ReviewIn, db: DbSession, settings: AppSettings, user: LabelerUser
) -> ReviewOut:
    """Creates the reader's review or replaces it. A conversation takes two
    reviews from two different reviewers; a third reviewer gets 409. Failure
    labels are saved through the label routes."""
    conversation = get_ready_conversation(db, settings, conversation_id)
    review = db.scalar(
        select(Review).where(
            Review.conversation_id == conversation.id, Review.reviewer_id == user.id
        )
    )
    if review is None:
        if not _open_for(conversation, user.id, settings.reviews_per_conversation):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                FULL_MESSAGE.format(count=settings.reviews_per_conversation),
            )
        review = Review(conversation_id=conversation.id, reviewer_id=user.id)
        db.add(review)
    for key, value in body.model_dump().items():
        setattr(review, key, value.strip() if key in TEXT_FIELDS else value)
    try:
        db.commit()
    except IntegrityError:
        # Two requests from the same reviewer at once.
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Your review was saved by another request. Reload the page."
        ) from None
    return review_out(review)
