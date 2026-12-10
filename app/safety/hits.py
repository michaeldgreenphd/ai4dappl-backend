"""Store the hits of the red-flag check."""

from sqlalchemy.orm import Session

from app.enums import TurnRole
from app.models import RedFlagHit, Turn
from app.safety.red_flags import RedFlagMatch, RedFlagRules


def record_red_flag_hits(db: Session, turn: Turn, rules: RedFlagRules) -> list[RedFlagMatch]:
    """Run the red-flag check on a stored user turn and write one row per rule
    that fired. Returns the matches. Assistant turns are not checked."""
    if turn.role != TurnRole.USER:
        return []
    matches = rules.check(turn.text)
    for match in matches:
        db.add(
            RedFlagHit(
                conversation_id=turn.conversation_id,
                turn_id=turn.id,
                rule_id=match.rule.id,
                rules_version=rules.version,
                matched_text=match.matched_text,
            )
        )
    return matches
