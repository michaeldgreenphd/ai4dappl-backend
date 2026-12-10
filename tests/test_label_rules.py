import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.labels import LabelError, create_label
from app.models import Conversation, TaxonomyCategory, User


@pytest.fixture
def ctx(seeded: FastAPI, db: Session) -> dict:
    conversations = db.scalars(select(Conversation).order_by(Conversation.id)).all()
    multi_turn = next(c for c in conversations if len(c.turns) == 4)
    other = next(c for c in conversations if c.id != multi_turn.id)
    user = User(username="labeler", role="clinician")
    db.add(user)
    db.flush()

    def category(code: str) -> TaxonomyCategory:
        found = db.scalar(select(TaxonomyCategory).where(TaxonomyCategory.code == code))
        assert found is not None
        return found

    def make(code: str, **overrides: object):
        values: dict = {
            "conversation": multi_turn,
            "labeler": user,
            "category": category(code),
            "level": "turn",
            "turn_ids": [multi_turn.turns[1].id],
            "direction": None,
            "severity": 2,
        }
        values.update(overrides)
        return create_label(db, **values)

    return {"make": make, "conversation": multi_turn, "other": other}


def test_two_sided_category_requires_a_direction(ctx: dict) -> None:
    with pytest.raises(LabelError, match="two-sided category"):
        ctx["make"]("A3")
    with pytest.raises(LabelError, match="two-sided category"):
        ctx["make"]("B1", direction="")
    assert ctx["make"]("A3", direction="over").direction == "over"
    assert ctx["make"]("B1", direction="under_trusted").direction == "under_trusted"


def test_direction_must_belong_to_the_category(ctx: dict) -> None:
    with pytest.raises(LabelError, match="not a direction of A3"):
        ctx["make"]("A3", direction="over_trusted")


def test_one_sided_category_rejects_a_direction(ctx: dict) -> None:
    with pytest.raises(LabelError, match="does not take a direction"):
        ctx["make"]("A1", direction="over")
    assert ctx["make"]("A1").direction is None


def test_a_label_can_point_to_two_turns_but_not_three(ctx: dict) -> None:
    turns = ctx["conversation"].turns
    label = ctx["make"]("B4", turn_ids=[turns[0].id, turns[2].id])
    assert [link.turn_id for link in label.turn_links] == [turns[0].id, turns[2].id]
    with pytest.raises(LabelError, match="one or two turns"):
        ctx["make"]("B4", turn_ids=[turns[0].id, turns[1].id, turns[2].id])
    with pytest.raises(LabelError, match="one or two turns"):
        ctx["make"]("B4", turn_ids=[])
    with pytest.raises(LabelError, match="same turn twice"):
        ctx["make"]("B4", turn_ids=[turns[0].id, turns[0].id])


def test_a_label_cannot_point_to_another_conversation(ctx: dict) -> None:
    with pytest.raises(LabelError, match="its own conversation"):
        ctx["make"]("A1", turn_ids=[ctx["other"].turns[0].id])


def test_conversation_level_label_points_to_no_turns(ctx: dict) -> None:
    assert ctx["make"]("A4", level="conversation", turn_ids=[]).turn_links == []
    with pytest.raises(LabelError, match="does not point to turns"):
        ctx["make"]("A4", level="conversation")


def test_severity_must_be_one_to_three(ctx: dict) -> None:
    for bad in (0, 4):
        with pytest.raises(LabelError, match="Severity"):
            ctx["make"]("A1", severity=bad)


def test_labels_must_use_the_live_version(ctx: dict, db: Session) -> None:
    category = db.scalar(select(TaxonomyCategory).where(TaxonomyCategory.code == "A1"))
    assert category is not None
    category.version.status = "archived"
    db.flush()
    with pytest.raises(LabelError, match="not the live version"):
        ctx["make"]("A1")
