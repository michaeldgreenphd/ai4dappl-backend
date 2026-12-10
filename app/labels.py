"""Create a label, with the rules that every label must satisfy.

The API and the seed script both go through create_label, so the rules cannot
be skipped.
"""

from sqlalchemy.orm import Session

from app.enums import LabelLevel, TaxonomyStatus
from app.models import Conversation, Label, LabelTurn, TaxonomyCategory, User


class LabelError(ValueError):
    """The label breaks a rule. The message is safe to show to the labeler."""


def create_label(
    db: Session,
    *,
    conversation: Conversation,
    labeler: User,
    category: TaxonomyCategory,
    level: str,
    turn_ids: list[int],
    direction: str | None,
    severity: int,
    rationale: str = "",
    require_live_version: bool = True,
) -> Label:
    if require_live_version and category.version.status != TaxonomyStatus.LIVE:
        raise LabelError(
            f"Category {category.code} belongs to taxonomy version "
            f"{category.version.version}, which is not the live version."
        )

    # A two-sided category must come with a direction; other categories must not.
    if category.has_direction:
        allowed = [d["code"] for d in category.directions]
        if not direction:
            raise LabelError(
                f"{category.code} ({category.name}) is a two-sided category. "
                f"Choose a direction: {', '.join(allowed)}."
            )
        if direction not in allowed:
            raise LabelError(
                f"{direction!r} is not a direction of {category.code}. "
                f"Choose one of: {', '.join(allowed)}."
            )
    elif direction:
        raise LabelError(f"{category.code} ({category.name}) does not take a direction.")

    if severity not in (1, 2, 3):
        raise LabelError("Severity must be 1, 2 or 3.")

    conversation_turn_ids = {turn.id for turn in conversation.turns}
    if level == LabelLevel.TURN:
        if not 1 <= len(turn_ids) <= 2:
            raise LabelError("A turn-level label points to one or two turns.")
        if len(set(turn_ids)) != len(turn_ids):
            raise LabelError("A label cannot point to the same turn twice.")
        if not set(turn_ids) <= conversation_turn_ids:
            raise LabelError("A label can only point to turns of its own conversation.")
    elif level == LabelLevel.CONVERSATION:
        if turn_ids:
            raise LabelError("A conversation-level label does not point to turns.")
    else:
        raise LabelError("Level must be 'turn' or 'conversation'.")

    label = Label(
        conversation=conversation,
        labeler=labeler,
        category=category,
        level=level,
        direction=direction or None,
        severity=severity,
        rationale=rationale.strip(),
    )
    db.add(label)
    for position, turn_id in enumerate(turn_ids):
        db.add(LabelTurn(label=label, turn_id=turn_id, position=position))
    db.flush()
    return label
