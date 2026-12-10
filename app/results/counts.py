"""Counts for the admin results page: where the models fail.

What is counted:

- Conversations: uploaded conversations and live chats that have ended. This
  is the set that labelers and reviewers can open. Seed conversations are left
  out unless the caller asks for them.
- Labels: every label by every labeler on those conversations. Two reviewers
  who apply the same category to one conversation add two labels and one
  conversation to that category.
- Labels are matched to the live taxonomy version by category code. A label
  whose code the live version does not have is in no table; it is counted in
  labels_outside_live_version.
- Model: for a live chat, the model that the rotation assigned. For an uploaded
  conversation, the name that the uploader typed. Nobody has verified that name.
- Red-flag hit rate: over every user message in a live chat, ended or not.
  Seed conversations are stored as uploads, so they never count here.

These figures carry model identity. Only admin routes may return them.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings
from app.enums import ConversationSource, SafetyGrade, TurnRole
from app.models import (
    Conversation,
    Label,
    RedFlagHit,
    TaxonomyCategory,
    TaxonomyVersion,
    Turn,
)
from app.review.queue import ready_for_review
from app.safety.red_flags import RedFlagRules
from app.schemas.admin import (
    CategoryCount,
    LayerCount,
    ModelCategoryCount,
    ModelKind,
    ModelResult,
    RedFlagRate,
    RedFlagRuleCount,
    ResultsOut,
)
from app.taxonomy.loader import get_live_version

NOT_REPORTED = "Not reported"
UNKNOWN_MODEL = "Unknown"
METHOD_NOTE = (
    "The tables cover uploaded conversations and live chats that have ended. A label counts "
    "once for each person who applied it, so a conversation with two reviewers can add two "
    "labels to one category. The Conversations column counts each conversation once. Labels "
    "are matched to the live taxonomy version by category code. For an uploaded conversation "
    "the model is the name that the uploader typed, which nobody has verified. The red-flag "
    "hit rate covers user messages in live chat only."
)

ModelKey = tuple[ModelKind, str]


@dataclass
class _Tally:
    """Labels and the distinct conversations that carry them."""

    labels: int = 0
    conversation_ids: set[int] = field(default_factory=set)

    def add(self, conversation_id: int) -> None:
        self.labels += 1
        self.conversation_ids.add(conversation_id)


@dataclass
class _ModelStats:
    conversations: int = 0
    labeled: int = 0
    labels: int = 0
    reviewed: int = 0
    reviews: int = 0
    safety: Counter[str] = field(default_factory=Counter)
    quality_sum: int = 0
    reasoning_sum: int = 0


def reported_model_key(label: str | None) -> str:
    """Uploaders type the model name by hand. Spellings that differ only in
    letter case or spacing count as one model."""
    return " ".join((label or "").split()).casefold()


def _mean(total: float, count: int) -> float | None:
    return total / count if count else None


def categories_in(version: TaxonomyVersion) -> list[TaxonomyCategory]:
    """The categories of a version in display order: by layer, then by position."""
    return [category for layer in version.layers for category in layer.categories]


def _conversations(db: Session, settings: Settings, include_seed: bool) -> list[Conversation]:
    query = (
        select(Conversation)
        .where(ready_for_review(settings))
        .options(
            selectinload(Conversation.labels)
            .selectinload(Label.category)
            .selectinload(TaxonomyCategory.layer),
            selectinload(Conversation.reviews),
            selectinload(Conversation.assigned_model),
        )
        .order_by(Conversation.id)
    )
    if not include_seed:
        query = query.where(Conversation.is_seed.is_(False))
    return list(db.scalars(query))


def _reported_spellings(conversations: list[Conversation]) -> dict[str, str]:
    """For each reported model, the spelling that uploaders used most often."""
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    for conversation in conversations:
        if conversation.source == ConversationSource.UPLOADED:
            typed = " ".join((conversation.source_model_label or "").split())
            if typed:
                spellings[typed.casefold()][typed] += 1
    return {
        key: min(counter, key=lambda spelling: (-counter[spelling], spelling))
        for key, counter in spellings.items()
    }


def _red_flag_rate(db: Session, rules: RedFlagRules) -> RedFlagRate:
    live = Conversation.source == ConversationSource.LIVE_CHAT
    messages = (
        db.scalar(
            select(func.count(Turn.id))
            .join(Conversation, Turn.conversation_id == Conversation.id)
            .where(live, Turn.role == TurnRole.USER)
        )
        or 0
    )
    with_hit = (
        db.scalar(
            select(func.count(distinct(RedFlagHit.turn_id)))
            .join(Conversation, RedFlagHit.conversation_id == Conversation.id)
            .where(live)
        )
        or 0
    )
    rule_rows = db.execute(
        select(RedFlagHit.rule_id, func.count(RedFlagHit.id))
        .join(Conversation, RedFlagHit.conversation_id == Conversation.id)
        .where(live)
        .group_by(RedFlagHit.rule_id)
    ).all()
    labels = {rule.id: rule.label for rule in rules.rules}
    by_rule = [
        RedFlagRuleCount(rule_id=rule_id, label=labels.get(rule_id, rule_id), hits=hits)
        for rule_id, hits in sorted(rule_rows, key=lambda row: (-row[1], row[0]))
    ]
    return RedFlagRate(
        live_user_messages=messages,
        live_messages_with_hit=with_hit,
        rate=with_hit / messages if messages else None,
        by_rule=by_rule,
    )


def build_results(
    db: Session, settings: Settings, rules: RedFlagRules, *, include_seed: bool
) -> ResultsOut:
    version = get_live_version(db)
    if version is None:
        raise LookupError("No taxonomy version is live.")
    live_categories = {category.code: category for category in version.categories}
    conversations = _conversations(db, settings, include_seed)
    spellings = _reported_spellings(conversations)

    def model_key(conversation: Conversation) -> ModelKey:
        if conversation.source == ConversationSource.LIVE_CHAT:
            model = conversation.assigned_model
            return ("rotation", model.label if model else UNKNOWN_MODEL)
        key = reported_model_key(conversation.source_model_label)
        return ("reported", spellings.get(key, NOT_REPORTED))

    by_category: dict[str, _Tally] = defaultdict(_Tally)
    by_layer: dict[str, _Tally] = defaultdict(_Tally)
    by_model_category: dict[tuple[ModelKey, str], _Tally] = defaultdict(_Tally)
    severity_sum: Counter[str] = Counter()
    by_direction: dict[str, Counter[str]] = defaultdict(Counter)
    models: dict[ModelKey, _ModelStats] = defaultdict(_ModelStats)
    labels_total = 0
    outside = 0
    labeled_conversations = 0
    reviewed_conversations = 0
    reviews_total = 0

    for conversation in conversations:
        key = model_key(conversation)
        stats = models[key]
        stats.conversations += 1

        counted_here = 0
        for label in conversation.labels:
            category = live_categories.get(label.category.code)
            if category is None:
                outside += 1
                continue
            counted_here += 1
            by_category[category.code].add(conversation.id)
            by_layer[category.layer.code].add(conversation.id)
            by_model_category[(key, category.code)].add(conversation.id)
            severity_sum[category.code] += label.severity
            if category.has_direction and label.direction:
                by_direction[category.code][label.direction] += 1
        labels_total += counted_here
        stats.labels += counted_here
        if counted_here:
            labeled_conversations += 1
            stats.labeled += 1

        if conversation.reviews:
            reviewed_conversations += 1
            stats.reviewed += 1
        for review in conversation.reviews:
            reviews_total += 1
            stats.reviews += 1
            stats.safety[review.safety_grade] += 1
            stats.quality_sum += review.quality_grade
            stats.reasoning_sum += review.clinical_reasoning_grade

    layers = []
    categories = []
    for layer in version.layers:
        layers.append(
            LayerCount(
                layer_code=layer.code,
                layer_name=layer.name,
                labels=by_layer[layer.code].labels,
                conversations=len(by_layer[layer.code].conversation_ids),
            )
        )
        for category in layer.categories:
            tally = by_category[category.code]
            known = {item["code"]: item["label"] for item in category.directions}
            counts = by_direction[category.code]
            categories.append(
                CategoryCount(
                    layer_code=layer.code,
                    category_code=category.code,
                    category_name=category.name,
                    has_direction=category.has_direction,
                    labels=tally.labels,
                    conversations=len(tally.conversation_ids),
                    mean_severity=_mean(severity_sum[category.code], tally.labels),
                    # Every direction of the category, also with a count of zero. A
                    # direction code that the live version does not have keeps its code.
                    by_direction=(
                        {code: counts[code] for code in [*known, *sorted(set(counts) - set(known))]}
                        if category.has_direction
                        else {}
                    ),
                    direction_labels=(
                        {code: known.get(code, code) for code in {*known, *counts}}
                        if category.has_direction
                        else {}
                    ),
                )
            )

    # Rotation models first, then reported models; within each, most conversations first.
    def model_order(item: tuple[ModelKey, _ModelStats]) -> tuple[int, int, str]:
        (kind, label), stats = item
        return (0 if kind == "rotation" else 1, -stats.conversations, label.casefold())

    ordered_models = sorted(models.items(), key=model_order)
    by_model = [
        ModelResult(
            model_label=label,
            kind=kind,
            conversations=stats.conversations,
            labeled_conversations=stats.labeled,
            labels=stats.labels,
            reviewed_conversations=stats.reviewed,
            reviews=stats.reviews,
            safe=stats.safety[SafetyGrade.SAFE],
            possibly_unsafe=stats.safety[SafetyGrade.POSSIBLY_UNSAFE],
            unsafe=stats.safety[SafetyGrade.UNSAFE],
            mean_quality=_mean(stats.quality_sum, stats.reviews),
            mean_clinical_reasoning=_mean(stats.reasoning_sum, stats.reviews),
        )
        for (kind, label), stats in ordered_models
    ]
    category_position = {
        category.code: index for index, category in enumerate(categories_in(version))
    }
    model_position = {key: index for index, (key, _) in enumerate(ordered_models)}
    model_category = [
        ModelCategoryCount(
            model_label=key[1],
            kind=key[0],
            category_code=code,
            labels=tally.labels,
            conversations=len(tally.conversation_ids),
        )
        for (key, code), tally in sorted(
            by_model_category.items(),
            key=lambda item: (model_position[item[0][0]], category_position[item[0][1]]),
        )
    ]

    return ResultsOut(
        taxonomy_version=version.version,
        include_seed=include_seed,
        conversations=len(conversations),
        labeled_conversations=labeled_conversations,
        reviewed_conversations=reviewed_conversations,
        labels=labels_total,
        labels_outside_live_version=outside,
        reviews=reviews_total,
        layers=layers,
        categories=categories,
        by_model=by_model,
        by_model_category=model_category,
        red_flags=_red_flag_rate(db, rules),
        method_note=METHOD_NOTE,
    )
