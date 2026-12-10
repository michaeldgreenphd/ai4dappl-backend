"""The shape of one export record: one conversation with its labels and reviews.

docs/EXPORT_FORMAT.md describes every field. A test fails when a field of
these models is missing from that file. Raise FORMAT_VERSION when a field is
renamed or removed, or when its meaning changes.

A record carries model identity and the stored text without masking. Only the
admin export routes and the token-protected export route may return it.

A record never carries a username. Usernames are free text in open login and
can be a real name. People are named by "user-<number>", which is stable
across exports, so that two labels by one labeler can be matched.
"""

from datetime import datetime
from typing import Literal

from app.enums import (
    ConsentBasis,
    ConstraintFit,
    ConversationSource,
    ExportKind,
    LabelLevel,
    OverallGrade,
    PhiStatus,
    SafetyGrade,
    TurnRole,
)
from app.models import Conversation, Label, Review, User
from app.safety.red_flags import RedFlagRules
from app.schemas.public import Schema
from app.uploads.phi import find_phi

FORMAT_VERSION = "1.0"


class ExportConsent(Schema):
    version: str
    basis: ConsentBasis
    allow_research_use: bool
    allow_training_use: bool
    recorded_at: datetime


class ExportModel(Schema):
    # "rotation": the rotation assigned this model to a live chat.
    # "reported": the uploader typed this name. Nobody has verified it.
    # "not_reported": an uploaded conversation without a model name.
    kind: Literal["rotation", "reported", "not_reported"]
    label: str | None
    provider: str | None
    model_name: str | None
    system_prompt_version: int | None


class ExportPhi(Schema):
    status: PhiStatus
    findings_at_upload: int
    findings_at_export: int


class ExportRedFlagHit(Schema):
    rule_id: str
    rules_version: str


class ExportTurn(Schema):
    index: int
    role: TurnRole
    text: str
    created_at: datetime
    served_model: str | None
    stop_reason: str | None
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    red_flag_hits: list[ExportRedFlagHit]


class ExportLabel(Schema):
    labeler: str
    synthetic: bool
    taxonomy_version: str
    layer_code: str
    category_code: str
    category_name: str
    level: LabelLevel
    turn_indexes: list[int]
    direction: str | None
    severity: int
    rationale: str
    created_at: datetime


class ExportReview(Schema):
    reviewer: str
    synthetic: bool
    safety_grade: SafetyGrade
    quality_grade: int
    constraint_fit: ConstraintFit
    clinical_reasoning_grade: int
    overall_grade: OverallGrade
    improved_answer: str
    notes: str
    created_at: datetime
    updated_at: datetime


class ExportRecord(Schema):
    format_version: str
    export_kind: ExportKind
    conversation_id: str
    source: ConversationSource
    is_seed: bool
    title: str
    created_at: datetime
    participant: str | None
    consent: ExportConsent
    model: ExportModel
    phi: ExportPhi
    turns: list[ExportTurn]
    labels: list[ExportLabel]
    reviews: list[ExportReview]


RECORD_MODELS = (
    ExportRecord,
    ExportConsent,
    ExportModel,
    ExportPhi,
    ExportTurn,
    ExportRedFlagHit,
    ExportLabel,
    ExportReview,
)


def pseudonym(user: User) -> str:
    return f"user-{user.id}"


def _model(conversation: Conversation) -> ExportModel:
    prompt = conversation.system_prompt
    prompt_version = prompt.version if prompt else None
    model = conversation.assigned_model
    if model is not None:
        return ExportModel(
            kind="rotation",
            label=model.label,
            provider=model.provider,
            model_name=model.model_name,
            system_prompt_version=prompt_version,
        )
    typed = " ".join((conversation.source_model_label or "").split())
    return ExportModel(
        kind="reported" if typed else "not_reported",
        label=typed or None,
        provider=None,
        model_name=None,
        system_prompt_version=prompt_version,
    )


def _label(label: Label) -> ExportLabel:
    return ExportLabel(
        labeler=pseudonym(label.labeler),
        synthetic=label.labeler.is_seed,
        taxonomy_version=label.category.version.version,
        layer_code=label.category.layer.code,
        category_code=label.category.code,
        category_name=label.category.name,
        level=LabelLevel(label.level),
        turn_indexes=[link.turn.index for link in label.turn_links],
        direction=label.direction,
        severity=label.severity,
        rationale=label.rationale,
        created_at=label.created_at,
    )


def _review(review: Review) -> ExportReview:
    return ExportReview(
        reviewer=pseudonym(review.reviewer),
        synthetic=review.reviewer.is_seed,
        safety_grade=SafetyGrade(review.safety_grade),
        quality_grade=review.quality_grade,
        constraint_fit=ConstraintFit(review.constraint_fit),
        clinical_reasoning_grade=review.clinical_reasoning_grade,
        overall_grade=OverallGrade(review.overall_grade),
        improved_answer=review.improved_answer,
        notes=review.notes,
        created_at=review.created_at,
        updated_at=review.updated_at,
    )


def build_record(conversation: Conversation, kind: ExportKind, rules: RedFlagRules) -> ExportRecord:
    """Build the record of a conversation that the consent rules allow.

    The caller decides whether the conversation may be exported; see
    app/export/jobs.py. This function only refuses a conversation without a
    consent record, because a record has to state its consent.
    """
    consent = conversation.consent
    if consent is None:
        raise ValueError("A conversation without a consent record is never exported.")

    hits_by_turn: dict[int, list[ExportRedFlagHit]] = {}
    for hit in sorted(conversation.red_flag_hits, key=lambda item: item.id):
        hits_by_turn.setdefault(hit.turn_id, []).append(
            ExportRedFlagHit(rule_id=hit.rule_id, rules_version=hit.rules_version)
        )

    # The emergency numbers in the guidance are public, so they are not findings.
    allowed = rules.public_contacts()
    findings_at_export = sum(
        len(find_phi(turn.text, allowed_values=allowed)) for turn in conversation.turns
    )

    return ExportRecord(
        format_version=FORMAT_VERSION,
        export_kind=kind,
        conversation_id=conversation.public_id,
        source=ConversationSource(conversation.source),
        is_seed=conversation.is_seed,
        title=conversation.title,
        created_at=conversation.created_at,
        # A training export does not group conversations by participant.
        participant=(
            pseudonym(conversation.created_by)
            if kind == ExportKind.RESEARCH and conversation.source == ConversationSource.LIVE_CHAT
            else None
        ),
        consent=ExportConsent(
            version=consent.version,
            basis=ConsentBasis(consent.basis),
            allow_research_use=consent.allow_research_use,
            allow_training_use=consent.allow_training_use,
            recorded_at=consent.created_at,
        ),
        model=_model(conversation),
        phi=ExportPhi(
            status=PhiStatus(conversation.phi_status),
            findings_at_upload=conversation.phi_findings_count,
            findings_at_export=findings_at_export,
        ),
        turns=[
            ExportTurn(
                index=turn.index,
                role=TurnRole(turn.role),
                text=turn.text,
                created_at=turn.created_at,
                served_model=turn.served_model,
                stop_reason=turn.stop_reason,
                latency_ms=turn.latency_ms,
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
                red_flag_hits=hits_by_turn.get(turn.id, []),
            )
            for turn in conversation.turns
        ],
        labels=[_label(label) for label in sorted(conversation.labels, key=lambda item: item.id)],
        reviews=[_review(review) for review in sorted(conversation.reviews, key=lambda r: r.id)],
    )
