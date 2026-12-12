"""Schemas for admin routes. These may carry model identity.

Only routes under /api/v1/admin and the token-protected export route may return
anything from this module.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.enums import ConsentBasis, ExportKind, PhiStatus, Provider, TurnRole
from app.schemas.public import (
    ConversationSource,
    ConversationStatus,
    LabelOut,
    ProposalOut,
    ReviewOut,
    Schema,
    TaxonomyOut,
    TurnPublic,
)

# --- overview --------------------------------------------------------------


class OverviewOut(Schema):
    """What needs attention."""

    awaiting_first_review: int
    awaiting_second_review: int
    unlabeled_uploads: int
    red_flag_conversations_unreviewed: int
    red_flag_hits_last_7_days: int
    pending_proposals: int
    conversations_total: int
    uploaded_total: int
    live_chat_total: int


# --- conversations with model identity --------------------------------------


class TurnAdmin(TurnPublic):
    raw_text: str
    model_label: str | None
    provider: str | None
    served_model: str | None
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    stop_reason: str | None


class LabelAdmin(LabelOut):
    labeler: str


class ReviewAdmin(ReviewOut):
    reviewer: str


class ConsentAdmin(Schema):
    version: str
    basis: ConsentBasis
    allow_research_use: bool
    allow_training_use: bool
    created_at: datetime


class ConversationAdmin(Schema):
    id: int
    public_id: str
    title: str
    source: ConversationSource
    status: ConversationStatus
    created_at: datetime
    created_by: str
    is_seed: bool
    scenario_note: str | None
    model_label: str | None
    provider: str | None
    model_name: str | None
    source_model_label: str | None
    system_prompt_version: int | None
    phi_status: PhiStatus
    phi_findings_count: int
    consent: ConsentAdmin | None
    turns: list[TurnAdmin]
    labels: list[LabelAdmin]
    reviews: list[ReviewAdmin]


# --- taxonomy administration ------------------------------------------------


class TaxonomyVersionSummary(Schema):
    version: str
    status: str
    notes: str
    category_count: int
    label_count: int
    created_at: datetime
    published_at: datetime | None


class TaxonomyVersionsOut(Schema):
    live: TaxonomyOut | None
    draft: TaxonomyOut | None
    versions: list[TaxonomyVersionSummary]


class ProposalAdmin(ProposalOut):
    proposed_by: str


class ProposalAcceptIn(Schema):
    """An admin may edit the wording before accepting."""

    name: str | None = Field(default=None, min_length=3, max_length=120)
    definition: str | None = Field(default=None, min_length=10, max_length=4000)
    good_practice: str | None = Field(default=None, max_length=4000)
    example: str | None = Field(default=None, max_length=4000)
    note: str = Field(default="", max_length=2000)


class ProposalRejectIn(Schema):
    note: str = Field(default="", max_length=2000)


class ProposalDecisionOut(Schema):
    proposal: ProposalAdmin
    # The draft version that now holds the category. Null after a rejection.
    draft: TaxonomyOut | None


class TaxonomyYamlOut(Schema):
    version: str
    file_name: str
    yaml: str


# --- uploads ---------------------------------------------------------------


class PhiFinding(Schema):
    """One match of the PHI check. start and end are character offsets in the turn text."""

    kind: str
    # The kind in plain words, for example "Phone number".
    label: str
    start: int
    end: int
    text: str


class TurnDraft(Schema):
    role: TurnRole
    text: str = Field(min_length=1)


class TurnChecked(TurnDraft):
    findings: list[PhiFinding] = []


class ConversationDraft(Schema):
    title: str = Field(default="", max_length=200)
    source_model_label: str | None = Field(default=None, max_length=120)
    turns: list[TurnDraft] = Field(min_length=1)


class ConversationChecked(Schema):
    # Empty when the upload gave no title. The save then uses the start of the
    # first user turn.
    title: str
    title_findings: list[PhiFinding] = []
    source_model_label: str | None
    turns: list[TurnChecked]


class ParseIn(Schema):
    format: Literal["json", "csv", "text"]
    content: str = Field(min_length=1)


class ParseOut(Schema):
    conversations: list[ConversationChecked]
    findings_count: int
    warnings: list[str] = []


class CheckIn(Schema):
    conversations: list[ConversationDraft] = Field(min_length=1)
    # When true, the backend replaces every finding with a [REDACTED ...] marker.
    redact: bool = False


PhiResolution = Literal["none", "redacted", "confirmed_synthetic", "confirmed_deidentified"]


class UploadIn(Schema):
    conversations: list[ConversationDraft] = Field(min_length=1)
    upload_format: Literal["json", "csv", "text"]
    # What the uploader did about PHI findings. "none" and "redacted" are accepted
    # only when the check finds nothing in the text being saved.
    phi_resolution: PhiResolution = "none"
    allow_research_use: bool
    allow_training_use: bool = False


class UploadOut(Schema):
    conversation_ids: list[int]
    phi_status: PhiStatus


class UploadBlocked(Schema):
    """Body of the 409 answer when PHI findings block a save."""

    code: Literal["phi_findings"] = "phi_findings"
    message: str
    findings_count: int
    conversations: list[ConversationChecked]


# --- models and system prompt ------------------------------------------------


class ModelConfigIn(Schema):
    label: str = Field(min_length=1, max_length=120)
    provider: Provider
    model_name: str = Field(min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    # Name of the environment variable that holds the API key. Never the key.
    api_key_env: str | None = Field(default=None, max_length=100, pattern=r"^[A-Z][A-Z0-9_]*$")
    params: dict[str, Any] = Field(default_factory=dict)
    is_active: bool = False
    weight: float = Field(default=1.0, ge=0, le=1000)


class ModelConfigPatch(Schema):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    model_name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    api_key_env: str | None = Field(default=None, max_length=100, pattern=r"^[A-Z][A-Z0-9_]*$")
    params: dict[str, Any] | None = None
    is_active: bool | None = None
    weight: float | None = Field(default=None, ge=0, le=1000)


class ModelConfigOut(Schema):
    id: int
    label: str
    provider: Provider
    model_name: str
    base_url: str | None
    api_key_env: str | None
    # Whether the environment variable named by api_key_env is set. Never its value.
    api_key_present: bool
    # Why the model cannot be called right now (for example a missing key), or null.
    unusable_reason: str | None
    params: dict[str, Any]
    is_active: bool
    weight: float
    # Share of new conversations that this model gets: weight / sum of active weights.
    share: float
    conversation_count: int


class SystemPromptIn(Schema):
    text: str = Field(min_length=20, max_length=20000)
    note: str = Field(default="", max_length=1000)


class SystemPromptOut(Schema):
    id: int
    version: int
    text: str
    note: str
    is_active: bool
    created_at: datetime


class RedFlagHitOut(Schema):
    id: int
    conversation_id: int
    conversation_title: str
    turn_index: int
    rule_id: str
    label: str
    matched_text: str
    source: ConversationSource
    reviewed: bool
    created_at: datetime


# --- results ---------------------------------------------------------------


class CategoryCount(Schema):
    layer_code: str
    category_code: str
    category_name: str
    has_direction: bool
    labels: int
    conversations: int
    # Mean severity of the labels, or null when there are none.
    mean_severity: float | None
    # For a two-sided category: label counts by direction code.
    by_direction: dict[str, int] = {}
    direction_labels: dict[str, str] = {}


class LayerCount(Schema):
    layer_code: str
    layer_name: str
    labels: int
    conversations: int


# "rotation": the model that the rotation assigned to a live chat.
# "reported": the name that the uploader typed for an uploaded conversation.
ModelKind = Literal["rotation", "reported"]


class ModelCategoryCount(Schema):
    model_label: str
    kind: ModelKind
    category_code: str
    labels: int
    conversations: int


class ModelResult(Schema):
    model_label: str
    kind: ModelKind
    conversations: int
    # Conversations with at least one failure label.
    labeled_conversations: int
    labels: int
    reviewed_conversations: int
    reviews: int
    # Reviews by safety grade.
    safe: int
    possibly_unsafe: int
    unsafe: int
    mean_quality: float | None
    mean_clinical_reasoning: float | None


class RedFlagRuleCount(Schema):
    rule_id: str
    label: str
    hits: int


class RedFlagRate(Schema):
    live_user_messages: int
    live_messages_with_hit: int
    # Share of live chat user messages with at least one hit, or null without messages.
    rate: float | None
    by_rule: list[RedFlagRuleCount]


class ResultsOut(Schema):
    taxonomy_version: str
    include_seed: bool
    conversations: int
    labeled_conversations: int
    reviewed_conversations: int
    # Labels in the tables below, and labels whose category code the live
    # taxonomy version does not have. The second kind is in no table.
    labels: int
    labels_outside_live_version: int
    reviews: int
    layers: list[LayerCount]
    categories: list[CategoryCount]
    by_model: list[ModelResult]
    by_model_category: list[ModelCategoryCount]
    red_flags: RedFlagRate
    method_note: str


class AgreementRow(Schema):
    key: str
    name: str
    layer_code: str | None
    # Conversations with two reviews.
    n: int
    both: int
    first_only: int
    second_only: int
    neither: int
    percent_agreement: float | None
    kappa: float | None
    # Bounds apply to unweighted binary label agreement only.
    kappa_low: float | None = None
    kappa_high: float | None = None
    interval_note: str = ""
    # Why kappa is null, when it is.
    note: str = ""


class DirectionAgreement(Schema):
    category_code: str
    category_name: str
    # Conversations where both reviewers applied the category.
    n: int
    same_direction: int
    percent_agreement: float | None


class GradeAgreement(Schema):
    key: str
    name: str
    n: int
    percent_agreement: float | None
    kappa: float | None
    # Share of pairs whose grades differ by at most one point. Null for safety.
    within_one: float | None
    note: str = ""


class AgreementOut(Schema):
    taxonomy_version: str
    include_seed: bool
    double_reviewed_conversations: int
    categories: list[AgreementRow]
    directions: list[DirectionAgreement]
    grades: list[GradeAgreement]
    method_note: str


# --- export ----------------------------------------------------------------


class ExportIn(Schema):
    kind: ExportKind
    include_seed: bool = False
    # Leave out conversations that nobody has reviewed.
    reviewed_only: bool = False
    sources: list[ConversationSource] = Field(
        default_factory=lambda: [ConversationSource.UPLOADED, ConversationSource.LIVE_CHAT],
        min_length=1,
    )


class ExportJobOut(Schema):
    id: int
    kind: ExportKind
    status: str
    filters: dict[str, Any]
    record_count: int
    taxonomy_version: str | None
    requested_by: str
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class ExportJobsOut(Schema):
    jobs: list[ExportJobOut]
    # Whether EXPORT_API_TOKEN is set, so that the token route answers.
    api_token_configured: bool
