"""Category proposals from labelers. A proposal never changes the live taxonomy."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.auth.deps import DbSession, LabelerUser
from app.models import CategoryProposal, Conversation
from app.schemas.public import ProposalIn, ProposalOut
from app.serializers import proposal_out
from app.taxonomy.loader import get_live_version

router = APIRouter(prefix="/proposals", tags=["proposals"])


@router.post(
    "",
    response_model=ProposalOut,
    status_code=status.HTTP_201_CREATED,
    summary="Propose a category",
)
def create_proposal(body: ProposalIn, db: DbSession, user: LabelerUser) -> ProposalOut:
    """The proposal goes to the admin queue. The live taxonomy does not change
    until an admin accepts the proposal into a draft version and publishes it."""
    live = get_live_version(db)
    if live is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No taxonomy version is live.")
    if body.layer_code not in {layer.code for layer in live.layers}:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The live taxonomy has no layer {body.layer_code}.",
        )
    codes = [direction.code for direction in body.directions]
    if body.has_direction:
        if len(codes) < 2 or len(set(codes)) != len(codes):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "A two-sided category needs at least two directions with different codes.",
            )
    elif codes:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Directions were given, but the category is not marked as two-sided.",
        )
    if body.source_conversation_id is not None and (
        db.get(Conversation, body.source_conversation_id) is None
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The source conversation does not exist."
        )
    proposal = CategoryProposal(
        proposed_by_id=user.id,
        layer_code=body.layer_code,
        name=body.name.strip(),
        definition=body.definition.strip(),
        good_practice=body.good_practice.strip(),
        example=body.example.strip(),
        has_direction=body.has_direction,
        directions=[direction.model_dump() for direction in body.directions],
        rationale=body.rationale.strip(),
        source_conversation_id=body.source_conversation_id,
    )
    db.add(proposal)
    db.commit()
    return proposal_out(proposal)


@router.get("", response_model=list[ProposalOut], summary="Your proposals")
def my_proposals(db: DbSession, user: LabelerUser) -> list[ProposalOut]:
    rows = db.scalars(
        select(CategoryProposal)
        .where(CategoryProposal.proposed_by_id == user.id)
        .order_by(CategoryProposal.created_at.desc(), CategoryProposal.id.desc())
    )
    return [proposal_out(row) for row in rows]
