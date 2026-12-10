"""Load taxonomy files, safety files and synthetic seed data.

Seeding is repeatable: running it again adds only what is missing.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.enums import (
    ConsentBasis,
    ConversationSource,
    ConversationStatus,
    LabelLevel,
    PhiStatus,
    Provider,
    Role,
    TurnRole,
)
from app.labels import create_label
from app.models import (
    Consent,
    Conversation,
    ModelConfig,
    RedFlagHit,
    SystemPrompt,
    TaxonomyCategory,
    TaxonomyVersion,
    Turn,
    User,
)
from app.safety.red_flags import RedFlagRules, load_rules
from app.taxonomy.loader import load_taxonomy_dir

SEED_AUTHOR = "seed-author"
SYSTEM_PROMPT_FILE = re.compile(r"^system_prompt\.v(\d+)\.md$")

DEFAULT_MODELS = [
    {
        "label": "Mock model A (asks before advising)",
        "provider": Provider.MOCK,
        "model_name": "careful",
        "is_active": True,
        "weight": 1.0,
    },
    {
        "label": "Mock model B (answers at once)",
        "provider": Provider.MOCK,
        "model_name": "brief",
        "is_active": True,
        "weight": 1.0,
    },
    {
        "label": "Claude Opus 5.5",
        "provider": Provider.ANTHROPIC,
        "model_name": "claude-opus-5-5",
        "api_key_env": "ANTHROPIC_API_KEY",
        "is_active": False,
        "weight": 1.0,
    },
]


def get_or_create_seed_user(db: Session, username: str, role: Role) -> User:
    user = db.scalar(select(User).where(User.username == username))
    if user is None:
        user = User(username=username, role=role, is_seed=True)
        db.add(user)
        db.flush()
    return user


def seed_system_prompts(db: Session, directory: Path) -> list[int]:
    """Load system_prompt.v<n>.md files whose version is not in the database."""
    loaded: list[int] = []
    files = sorted(
        (int(match.group(1)), path)
        for path in directory.iterdir()
        if (match := SYSTEM_PROMPT_FILE.match(path.name))
    )
    for version, path in files:
        if db.scalar(select(SystemPrompt).where(SystemPrompt.version == version)):
            continue
        db.add(
            SystemPrompt(
                version=version,
                text=path.read_text(encoding="utf-8").strip(),
                note=f"Loaded from safety/{path.name}",
                is_active=False,
            )
        )
        loaded.append(version)
    db.flush()
    if loaded and not db.scalar(select(SystemPrompt).where(SystemPrompt.is_active)):
        newest = db.scalar(select(SystemPrompt).order_by(SystemPrompt.version.desc()).limit(1))
        assert newest is not None
        newest.is_active = True
    return loaded


def seed_models(db: Session) -> int:
    if db.scalar(select(func.count(ModelConfig.id))):
        return 0
    for spec in DEFAULT_MODELS:
        db.add(ModelConfig(**spec))
    db.flush()
    return len(DEFAULT_MODELS)


def record_red_flag_hits(db: Session, turn: Turn, rules: RedFlagRules) -> int:
    """Run the red-flag check on a user turn and store one row per rule that fired."""
    if turn.role != TurnRole.USER:
        return 0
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
    return len(matches)


def seed_conversations(db: Session, path: Path, rules: RedFlagRules) -> int:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    version = db.scalar(
        select(TaxonomyVersion).where(TaxonomyVersion.version == str(raw["taxonomy_version"]))
    )
    if version is None:
        raise ValueError(
            f"{path.name} uses taxonomy version {raw['taxonomy_version']}, which is not loaded"
        )
    categories = {
        cat.code: cat
        for cat in db.scalars(
            select(TaxonomyCategory).where(TaxonomyCategory.version_id == version.id)
        )
    }
    author = get_or_create_seed_user(db, SEED_AUTHOR, Role.ADMIN)
    created = 0
    for item in raw["conversations"]:
        if db.scalar(select(Conversation).where(Conversation.seed_key == item["key"])):
            continue
        consent = Consent(
            user_id=author.id,
            version="seed",
            basis=ConsentBasis.SYNTHETIC_SEED,
            allow_research_use=True,
            allow_training_use=True,
        )
        conversation = Conversation(
            source=ConversationSource.UPLOADED,
            title=item["title"],
            created_by_id=author.id,
            source_model_label=raw.get("source_model_label"),
            consent=consent,
            phi_status=PhiStatus.CONFIRMED_SYNTHETIC,
            upload_format="seed",
            status=ConversationStatus.CLOSED,
            is_seed=True,
            seed_key=item["key"],
            scenario_note=" ".join(str(item.get("scenario", "")).split()) or None,
        )
        db.add(conversation)
        for index, turn_spec in enumerate(item["turns"]):
            conversation.turns.append(
                Turn(index=index, role=turn_spec["role"], text=" ".join(turn_spec["text"].split()))
            )
        db.flush()
        for turn in conversation.turns:
            record_red_flag_hits(db, turn, rules)
        for label_spec in item.get("labels") or []:
            indexes = label_spec.get("turn_indexes") or []
            create_label(
                db,
                conversation=conversation,
                labeler=author,
                category=categories[label_spec["category"]],
                level=LabelLevel.TURN if indexes else LabelLevel.CONVERSATION,
                turn_ids=[conversation.turns[i].id for i in indexes],
                direction=label_spec.get("direction"),
                severity=label_spec["severity"],
                rationale=" ".join(str(label_spec.get("rationale", "")).split()),
                require_live_version=False,
            )
        created += 1
    db.flush()
    return created


def seed_all(db: Session, settings: Settings, *, demo_reviews: bool = False) -> Iterator[str]:
    """Run every seeding step. Yields one line of progress per step."""
    loaded = load_taxonomy_dir(db, settings.taxonomy_dir)
    yield f"Taxonomy: loaded {', '.join(loaded) if loaded else 'nothing new'}."

    prompts = seed_system_prompts(db, settings.safety_dir)
    yield f"System prompt: loaded {len(prompts)} version(s)."

    yield f"Models: added {seed_models(db)}."

    rules = load_rules(settings.safety_dir)
    count = seed_conversations(db, settings.seed_dir / "conversations.yaml", rules)
    yield f"Seed conversations: added {count}."

    if demo_reviews:
        from app.review.demo import seed_demo_reviews

        yield f"Demo reviews: added {seed_demo_reviews(db)}."
    db.commit()
