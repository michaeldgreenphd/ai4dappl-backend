"""Conversations and labels for labelers (admins and clinicians).

Every route here returns public schemas, to admins as well, so that labeling
stays blind to the model.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from app.auth.deps import AppSettings, DbSession, LabelerUser
from app.config import Settings
from app.enums import ConversationSource, Role
from app.labels import LabelError, create_label
from app.models import Conversation, Label, TaxonomyCategory
from app.review.queue import ready_for_review
from app.safety.deps import Rules
from app.schemas.public import ConversationDetail, ConversationList, LabelIn, LabelOut
from app.serializers import conversation_public, conversation_summary, label_out

router = APIRouter(tags=["conversations"])


def get_ready_conversation(db: Session, settings: Settings, conversation_id: int) -> Conversation:
    """The conversation, if labelers and reviewers may open it. A live chat that
    is still going on is not ready."""
    conversation = db.scalar(
        select(Conversation).where(Conversation.id == conversation_id, ready_for_review(settings))
    )
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This conversation does not exist.")
    return conversation


@router.get("/conversations", response_model=ConversationList, summary="List conversations")
def list_conversations(
    db: DbSession,
    settings: AppSettings,
    user: LabelerUser,
    source: ConversationSource | None = None,
    labeled: Literal["any", "by_me", "not_by_me"] = "any",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ConversationList:
    """Uploaded conversations and live chats that have ended, newest first."""
    conditions = [ready_for_review(settings)]
    if source is not None:
        conditions.append(Conversation.source == source)
    mine = exists().where(Label.conversation_id == Conversation.id, Label.labeler_id == user.id)
    if labeled == "by_me":
        conditions.append(mine)
    elif labeled == "not_by_me":
        conditions.append(~mine)

    total = db.scalar(select(func.count(Conversation.id)).where(*conditions)) or 0
    rows = db.scalars(
        select(Conversation)
        .where(*conditions)
        .options(
            selectinload(Conversation.turns),
            selectinload(Conversation.labels),
            selectinload(Conversation.reviews),
            selectinload(Conversation.red_flag_hits),
        )
        .order_by(Conversation.created_at.desc(), Conversation.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ConversationList(items=[conversation_summary(row, user.id) for row in rows], total=total)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    summary="A conversation with your labels",
)
def get_conversation(
    conversation_id: int, db: DbSession, settings: AppSettings, rules: Rules, user: LabelerUser
) -> ConversationDetail:
    conversation = get_ready_conversation(db, settings, conversation_id)
    return ConversationDetail(
        conversation=conversation_public(conversation, rules),
        labels=[
            label_out(label)
            for label in sorted(conversation.labels, key=lambda item: item.id)
            if label.labeler_id == user.id
        ],
    )


@router.post(
    "/conversations/{conversation_id}/labels",
    response_model=LabelOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a label",
)
def add_label(
    conversation_id: int, body: LabelIn, db: DbSession, settings: AppSettings, user: LabelerUser
) -> LabelOut:
    """A label on a two-sided category must state a direction. A label on any
    other category must not."""
    conversation = get_ready_conversation(db, settings, conversation_id)
    category = db.get(TaxonomyCategory, body.category_id)
    if category is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This category does not exist.")
    try:
        label = create_label(
            db,
            conversation=conversation,
            labeler=user,
            category=category,
            level=body.level,
            turn_ids=body.turn_ids,
            direction=body.direction,
            severity=body.severity,
            rationale=body.rationale,
        )
    except LabelError as error:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return label_out(label)


@router.delete(
    "/labels/{label_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Remove a label"
)
def delete_label(label_id: int, db: DbSession, user: LabelerUser) -> None:
    """A labeler can remove their own label. An admin can remove any label."""
    label = db.get(Label, label_id)
    if label is None or (label.labeler_id != user.id and user.role != Role.ADMIN):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This label does not exist.")
    db.delete(label)
    db.commit()
