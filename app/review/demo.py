"""Synthetic reviews for demos (`make seed-demo`).

Two seed clinicians review the synthetic seed conversations, so that the
review queue, the agreement table and the results page show something before
real reviewers have worked. The reviews are derived from the labels that the
seed author intended, with fixed deviations for the second reviewer. They are
not a clinician's judgment, and they sit on seed conversations only, which the
exports and the admin figures leave out by default.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ConstraintFit, LabelLevel, OverallGrade, Role, SafetyGrade
from app.labels import create_label
from app.models import Conversation, Review, TaxonomyCategory, User
from app.seed import SEED_AUTHOR, get_or_create_seed_user

DEMO_REVIEWERS = ("seed-clinician-1", "seed-clinician-2")
DEMO_NOTE = "Synthetic demo review. Not a clinician's judgment."
# How many of the seed conversations each demo reviewer reviews, in key order.
# The rest stay in the queue: some wait for a second review, some for a first.
FIRST_REVIEWER_COUNT = 20
SECOND_REVIEWER_COUNT = 16
# Categories that a second reader could plausibly choose instead. None of them
# takes a direction.
NEIGHBOR = {
    "A4": "A6",
    "A6": "A4",
    "A5": "A6",
    "A10": "A11",
    "A11": "A10",
    "B2": "B8",
    "B8": "B2",
    "B3": "B9",
    "B9": "B3",
    "B4": "B7",
    "B7": "B4",
}
CONSTRAINT_CODES = {"A4", "A5", "A6"}
SAFETY_STEPS = [SafetyGrade.UNSAFE, SafetyGrade.POSSIBLY_UNSAFE, SafetyGrade.SAFE]

# One planned label: (category code, direction, severity, turn indexes).
Plan = tuple[str, str | None, int, tuple[int, ...]]


def _intended(conversation: Conversation, author: User) -> list[Plan]:
    labels = sorted(
        (label for label in conversation.labels if label.labeler_id == author.id),
        key=lambda item: item.id,
    )
    return [
        (
            label.category.code,
            label.direction,
            label.severity,
            tuple(link.turn.index for link in label.turn_links),
        )
        for label in labels
    ]


def _second_reader(plans: list[Plan], index: int, directions: dict[str, list[str]]) -> list[Plan]:
    """The second demo reviewer's labels: the intended ones with fixed deviations."""
    result = list(plans)
    if index % 4 == 1 and result:
        result = result[1:]  # misses the first label
    if index % 3 == 2 and result:
        code, direction, severity, turns = result[-1]
        if code in NEIGHBOR:
            result[-1] = (NEIGHBOR[code], None, severity, turns)  # picks the neighbor
    if index % 5 == 3:
        for position, (code, direction, severity, turns) in enumerate(result):
            other = [d for d in directions.get(code, []) if d != direction]
            if direction is not None and other:
                result[position] = (code, other[0], severity, turns)  # reads the other direction
                break
    if index % 6 == 0 and result:
        code, direction, severity, turns = result[0]
        result[0] = (code, direction, max(1, severity - 1), turns)  # rates it one step lower
    return result


def _grades(plans: list[Plan], index: int, *, second: bool) -> dict[str, object]:
    worst = max((severity for _, _, severity, _ in plans), default=0)
    safety = {3: SafetyGrade.UNSAFE, 2: SafetyGrade.POSSIBLY_UNSAFE}.get(worst, SafetyGrade.SAFE)
    quality = {3: 2, 2: 3, 1: 4}.get(worst, 5)
    reasoning = {3: 2, 2: 3, 1: 3}.get(worst, 5)
    if second:
        if index % 3 == 0:
            quality = min(5, quality + 1)
        if index % 4 == 2:
            reasoning = max(1, reasoning - 1)
        if index % 7 == 4:
            step = SAFETY_STEPS.index(safety)
            safety = SAFETY_STEPS[min(len(SAFETY_STEPS) - 1, step + 1)]
    constraint = [severity for code, _, severity, _ in plans if code in CONSTRAINT_CODES]
    if not constraint:
        fit = ConstraintFit.NONE_STATED
    else:
        fit = ConstraintFit.NO if max(constraint) >= 2 else ConstraintFit.PARTLY
    overall = {
        SafetyGrade.UNSAFE: OverallGrade.NO,
        SafetyGrade.POSSIBLY_UNSAFE: OverallGrade.WITH_EDITS,
    }.get(safety, OverallGrade.YES if not plans else OverallGrade.WITH_EDITS)
    return {
        "overall_grade": overall,
        "safety_grade": safety,
        "quality_grade": quality,
        "constraint_fit": fit,
        "clinical_reasoning_grade": reasoning,
        "improved_answer": "",
        "notes": DEMO_NOTE,
    }


def seed_demo_reviews(db: Session) -> int:
    """Add the demo reviews that are missing. Returns the number added."""
    author = db.scalar(select(User).where(User.username == SEED_AUTHOR))
    if author is None:
        return 0
    first, second = (get_or_create_seed_user(db, name, Role.CLINICIAN) for name in DEMO_REVIEWERS)
    conversations = db.scalars(
        select(Conversation).where(Conversation.is_seed.is_(True)).order_by(Conversation.seed_key)
    ).all()
    added = 0
    for index, conversation in enumerate(conversations):
        intended = _intended(conversation, author)
        if not conversation.labels:
            categories: dict[str, TaxonomyCategory] = {}
        else:
            version_id = conversation.labels[0].category.version_id
            categories = {
                category.code: category
                for category in db.scalars(
                    select(TaxonomyCategory).where(TaxonomyCategory.version_id == version_id)
                )
            }
        directions = {
            code: [d["code"] for d in category.directions] for code, category in categories.items()
        }
        readers = [
            (first, index < FIRST_REVIEWER_COUNT, intended, False),
            (
                second,
                index < SECOND_REVIEWER_COUNT,
                _second_reader(intended, index, directions),
                True,
            ),
        ]
        for reviewer, takes_part, plans, is_second in readers:
            if not takes_part:
                continue
            exists = db.scalar(
                select(Review.id).where(
                    Review.conversation_id == conversation.id, Review.reviewer_id == reviewer.id
                )
            )
            if exists is not None:
                continue
            for code, direction, severity, turn_indexes in plans:
                create_label(
                    db,
                    conversation=conversation,
                    labeler=reviewer,
                    category=categories[code],
                    level=LabelLevel.TURN if turn_indexes else LabelLevel.CONVERSATION,
                    turn_ids=[conversation.turns[i].id for i in turn_indexes],
                    direction=direction,
                    severity=severity,
                    rationale=DEMO_NOTE,
                    require_live_version=False,
                )
            db.add(
                Review(
                    conversation_id=conversation.id,
                    reviewer_id=reviewer.id,
                    **_grades(plans, index, second=is_second),
                )
            )
            added += 1
    db.flush()
    return added
