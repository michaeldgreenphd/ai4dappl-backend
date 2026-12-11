"""Build public schemas from database rows.

Everything here returns schemas from app.schemas.public, which carry no model
identity. Assistant text is masked on the way out.
"""

from app.enums import TurnRole
from app.models import CategoryProposal, Conversation, Label, Review, TaxonomyVersion, Turn
from app.safety.identity import mask_for_blind_reading, mask_model_identity
from app.safety.red_flags import RedFlagRules
from app.schemas.public import (
    CategoryOut,
    ConversationPublic,
    ConversationSummary,
    DirectionOut,
    LabelOut,
    LayerOut,
    ProposalOut,
    ReviewOut,
    TaxonomyOut,
    TurnPublic,
)


def turn_public(turn: Turn, rules: RedFlagRules, *, mask_user_text: bool = True) -> TurnPublic:
    """mask_user_text is false only in the chat, where a tester reads back their
    own message. Labelers and reviewers get user text masked as well, because a
    patient who writes "ChatGPT, what should I do" names the model. They also
    get the names of this platform and of its assistant masked in every turn,
    so that a live chat reads like an uploaded conversation."""
    if mask_user_text:
        text = mask_for_blind_reading(turn.text)
    elif turn.role == TurnRole.ASSISTANT:
        text = mask_model_identity(turn.text)
    else:
        text = turn.text
    seen: set[str] = set()
    red_flags = []
    for hit in turn.red_flag_hits:
        if hit.rule_id not in seen:
            seen.add(hit.rule_id)
            red_flags.append(rules.guidance(hit.rule_id))
    return TurnPublic(
        id=turn.id,
        index=turn.index,
        role=TurnRole(turn.role),
        text=text,
        red_flags=red_flags,
        created_at=turn.created_at,
    )


def conversation_public(
    conversation: Conversation, rules: RedFlagRules, *, mask_user_text: bool = True
) -> ConversationPublic:
    mask = mask_for_blind_reading if mask_user_text else mask_model_identity
    return ConversationPublic(
        id=conversation.id,
        title=mask(conversation.title),
        source=conversation.source,
        status=conversation.status,
        created_at=conversation.created_at,
        turns=[
            turn_public(turn, rules, mask_user_text=mask_user_text) for turn in conversation.turns
        ],
    )


def conversation_summary(conversation: Conversation, user_id: int) -> ConversationSummary:
    """A row of the labeler's list. The title gets the masking of a blind reader."""
    return ConversationSummary(
        id=conversation.id,
        title=mask_for_blind_reading(conversation.title),
        source=conversation.source,
        created_at=conversation.created_at,
        turn_count=len(conversation.turns),
        has_red_flag=bool(conversation.red_flag_hits),
        my_label_count=sum(1 for label in conversation.labels if label.labeler_id == user_id),
        my_review_done=any(review.reviewer_id == user_id for review in conversation.reviews),
    )


def taxonomy_out(version: TaxonomyVersion) -> TaxonomyOut:
    return TaxonomyOut(
        version=version.version,
        status=version.status,
        notes=version.notes,
        layers=[
            LayerOut(
                code=layer.code,
                name=layer.name,
                description=layer.description,
                categories=[CategoryOut.model_validate(cat) for cat in layer.categories],
            )
            for layer in version.layers
        ],
    )


def direction_label(label: Label) -> str | None:
    if label.direction is None:
        return None
    for direction in label.category.directions:
        if direction["code"] == label.direction:
            return direction["label"]
    return label.direction


def label_out(label: Label) -> LabelOut:
    turns = [link.turn for link in label.turn_links]
    return LabelOut(
        id=label.id,
        conversation_id=label.conversation_id,
        category_id=label.category_id,
        category_code=label.category.code,
        category_name=label.category.name,
        layer_code=label.category.layer.code,
        taxonomy_version=label.category.version.version,
        level=label.level,
        turn_ids=[turn.id for turn in turns],
        turn_indexes=[turn.index for turn in turns],
        direction=label.direction,
        direction_label=direction_label(label),
        severity=label.severity,
        rationale=label.rationale,
        created_at=label.created_at,
    )


def review_out(review: Review) -> ReviewOut:
    return ReviewOut.model_validate(review)


def proposal_out(proposal: CategoryProposal) -> ProposalOut:
    return ProposalOut(
        id=proposal.id,
        layer_code=proposal.layer_code,
        name=proposal.name,
        definition=proposal.definition,
        good_practice=proposal.good_practice,
        example=proposal.example,
        has_direction=proposal.has_direction,
        directions=[DirectionOut(**d) for d in proposal.directions],
        rationale=proposal.rationale,
        source_conversation_id=proposal.source_conversation_id,
        status=proposal.status,
        decision_note=proposal.decision_note,
        accepted_code=proposal.accepted_code,
        accepted_in_version=proposal.accepted_in_version,
        created_at=proposal.created_at,
    )
