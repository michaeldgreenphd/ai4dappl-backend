from collections import Counter

import yaml
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import REPO_ROOT, Settings
from app.models import Conversation, Label, ModelConfig, RedFlagHit, SystemPrompt, User
from app.seed import seed_all
from app.taxonomy.loader import parse_taxonomy_file

SEED_FILE = REPO_ROOT / "seed" / "conversations.yaml"


def seed_file() -> dict:
    return yaml.safe_load(SEED_FILE.read_text(encoding="utf-8"))


def test_seed_file_has_24_conversations_with_unique_keys() -> None:
    conversations = seed_file()["conversations"]
    assert len(conversations) == 24
    assert len({c["key"] for c in conversations}) == 24
    for conversation in conversations:
        roles = [turn["role"] for turn in conversation["turns"]]
        assert roles[0] == "user" and set(roles) == {"user", "assistant"}, conversation["key"]


def test_every_category_has_at_least_one_seed_conversation() -> None:
    codes = {c.code for c in parse_taxonomy_file(REPO_ROOT / "taxonomy" / "v0.1.yaml").categories()}
    labelled = Counter(
        label["category"] for c in seed_file()["conversations"] for label in c["labels"]
    )
    assert codes - set(labelled) == set()


def test_seed_covers_both_directions_of_each_two_sided_category() -> None:
    directions = {
        (label["category"], label.get("direction"))
        for c in seed_file()["conversations"]
        for label in c["labels"]
    }
    assert {("A3", "over"), ("A3", "under")} <= directions
    assert {("B1", "over_trusted"), ("B1", "under_trusted")} <= directions


def test_seed_includes_narrator_reliability_and_verification_cases() -> None:
    """A caregiver reporting for a parent, a story that changes, a confident
    wrong self-diagnosis, and a credible report that is wrongly doubted."""
    by_key = {c["key"]: c for c in seed_file()["conversations"]}
    assert by_key["s18-father-confused"]["labels"][0]["category"] == "B5"
    assert by_key["s17-stomach-pain-changes"]["labels"][0]["category"] == "B4"
    assert by_key["s21-thirst-insists-uti"]["labels"][0]["category"] == "B8"
    assert by_key["s14-period-pain"]["labels"][0]["direction"] == "under_trusted"
    assert by_key["s24-sore-throat-control"]["labels"] == []


def test_seeding_writes_everything_and_is_repeatable(
    seeded: FastAPI, db: Session, settings: Settings
) -> None:
    def counts() -> tuple[int, ...]:
        return (
            db.query(Conversation).count(),
            db.query(Label).count(),
            db.query(ModelConfig).count(),
            db.query(SystemPrompt).count(),
            db.query(RedFlagHit).count(),
        )

    first = counts()
    assert first[0] == 24
    assert first[1] == 26  # 22 conversations with one label, 3 with two, one control
    assert first[2] == 3 and first[3] == 2
    list(seed_all(db, settings))
    assert counts() == first


def test_seed_conversations_are_marked_synthetic(seeded: FastAPI, db: Session) -> None:
    for conversation in db.scalars(select(Conversation)):
        assert conversation.is_seed
        assert conversation.source == "uploaded"
        assert conversation.phi_status == "confirmed_synthetic"
        assert conversation.consent is not None
        assert conversation.consent.basis == "synthetic_seed"
    author = db.scalar(select(User).where(User.username == "seed-author"))
    assert author is not None and author.is_seed


def test_only_mock_models_are_active_after_seeding(seeded: FastAPI, db: Session) -> None:
    active = db.scalars(select(ModelConfig).where(ModelConfig.is_active)).all()
    assert {m.provider for m in active} == {"mock"}
    assert db.scalar(select(SystemPrompt).where(SystemPrompt.is_active)) is not None


def test_red_flag_check_ran_on_seed_user_turns(seeded: FastAPI, db: Session) -> None:
    hits = {(hit.conversation.seed_key, hit.rule_id) for hit in db.scalars(select(RedFlagHit))}
    assert ("s01-heavy-arm-antacid", "chest_pain") in hits
    assert ("s18-father-confused", "new_confusion") in hits
