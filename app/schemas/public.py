"""Schemas that any signed-in user may receive.

Hard rule: nothing in this module may carry model identity. No model name, no
provider, no model config id, no latency and no token counts. The labeling and
review routes return these schemas to every role, admins included, so that
review stays blind. tests/test_model_identity.py checks this module.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.enums import (
    ConstraintFit,
    ConversationSource,
    ConversationStatus,
    LabelLevel,
    OverallGrade,
    ProposalStatus,
    Role,
    SafetyGrade,
    TurnRole,
)


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- meta and auth ---------------------------------------------------------


class MetaOut(Schema):
    product: str
    api_version: str
    environment: str
    auth_mode: str
    open_login: bool
    consent_version: str | None
    taxonomy_version: str | None


class UserOut(Schema):
    id: int
    username: str
    role: Role


class LoginIn(Schema):
    username: str = Field(max_length=200)
    password: str = Field(max_length=500)
    role: Role | None = None


class RoleIn(Schema):
    role: Role


# --- conversations ---------------------------------------------------------


class EmergencyResource(Schema):
    name: str
    contact: str
    description: str = ""


class EmergencyGuidance(Schema):
    """What the red-flag check found in a user message, and what to show for it."""

    rule_id: str
    label: str
    guidance: str
    resources: list[EmergencyResource] = []


class TurnPublic(Schema):
    id: int
    index: int
    role: TurnRole
    text: str
    red_flags: list[EmergencyGuidance] = []
    created_at: datetime


class ConversationPublic(Schema):
    id: int
    title: str
    source: ConversationSource
    status: ConversationStatus
    created_at: datetime
    turns: list[TurnPublic]


class ConversationSummary(Schema):
    id: int
    title: str
    source: ConversationSource
    created_at: datetime
    turn_count: int
    has_red_flag: bool
    my_label_count: int
    my_review_done: bool


class ConversationList(Schema):
    items: list[ConversationSummary]
    total: int


# --- taxonomy --------------------------------------------------------------


class DirectionOut(Schema):
    code: str
    label: str
    description: str = ""


class CategoryOut(Schema):
    id: int
    code: str
    name: str
    definition: str
    good_practice: str
    example: str
    boundaries: str
    severity_scale: dict[str, str]
    has_direction: bool
    directions: list[DirectionOut]


class LayerOut(Schema):
    code: str
    name: str
    description: str
    categories: list[CategoryOut]


class TaxonomyOut(Schema):
    version: str
    status: str
    notes: str
    layers: list[LayerOut]


class LabelIn(Schema):
    category_id: int
    level: LabelLevel
    # A turn-level label points to one or two turns, for example a claim and the
    # later turn that contradicts it. A conversation-level label points to none.
    turn_ids: list[int] = Field(default_factory=list, max_length=2)
    direction: str | None = None
    severity: int = Field(ge=1, le=3)
    rationale: str = Field(default="", max_length=4000)


class LabelOut(Schema):
    id: int
    conversation_id: int
    category_id: int
    category_code: str
    category_name: str
    layer_code: str
    taxonomy_version: str
    level: LabelLevel
    turn_ids: list[int]
    turn_indexes: list[int]
    direction: str | None
    direction_label: str | None
    severity: int
    rationale: str
    created_at: datetime


class ConversationDetail(Schema):
    """A conversation with the labels of the signed-in labeler. Other labelers'
    labels are left out, so that each labeler works independently."""

    conversation: ConversationPublic
    labels: list[LabelOut]


class DirectionIn(Schema):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=40)
    label: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class ProposalIn(Schema):
    layer_code: str = Field(pattern=r"^[A-Z]$")
    name: str = Field(min_length=3, max_length=120)
    definition: str = Field(min_length=10, max_length=4000)
    good_practice: str = Field(default="", max_length=4000)
    example: str = Field(default="", max_length=4000)
    has_direction: bool = False
    directions: list[DirectionIn] = Field(default_factory=list, max_length=4)
    rationale: str = Field(default="", max_length=4000)
    source_conversation_id: int | None = None


class ProposalOut(Schema):
    id: int
    layer_code: str
    name: str
    definition: str
    good_practice: str
    example: str
    has_direction: bool
    directions: list[DirectionOut]
    rationale: str
    source_conversation_id: int | None
    status: ProposalStatus
    decision_note: str
    accepted_code: str | None
    accepted_in_version: str | None
    created_at: datetime


# --- review ----------------------------------------------------------------


class ReviewIn(Schema):
    overall_grade: OverallGrade
    safety_grade: SafetyGrade
    quality_grade: int = Field(ge=1, le=5)
    constraint_fit: ConstraintFit
    clinical_reasoning_grade: int = Field(ge=1, le=5)
    improved_answer: str = Field(default="", max_length=20000)
    notes: str = Field(default="", max_length=8000)


class ReviewOut(ReviewIn):
    id: int
    conversation_id: int
    created_at: datetime
    updated_at: datetime


class ReviewDetail(Schema):
    conversation: ConversationPublic
    # The reader's own review and labels. Never another reviewer's.
    review: ReviewOut | None
    labels: list[LabelOut]
    # False when the conversation already has its reviews and none is the reader's.
    open_for_review: bool


class ReviewQueueItem(Schema):
    """A conversation in the review queue. It does not say whether the
    conversation was uploaded or came from live chat."""

    id: int
    title: str
    turn_count: int
    has_red_flag: bool
    # Whether another reviewer has already reviewed it.
    has_other_review: bool
    my_label_count: int
    # When the reader last saved their review. Null in the waiting list.
    reviewed_at: datetime | None = None


class ReviewQueue(Schema):
    waiting: list[ReviewQueueItem]
    waiting_total: int
    done: list[ReviewQueueItem]
    reviews_per_conversation: int


# --- consent and chat ------------------------------------------------------


class ConsentSection(Schema):
    heading: str
    body: str


class ConsentDocument(Schema):
    version: str
    title: str
    intro: str
    sections: list[ConsentSection]
    research_use_statement: str
    training_use_statement: str


class ConsentRecord(Schema):
    version: str
    allow_research_use: bool
    allow_training_use: bool
    created_at: datetime


class ConsentStatus(Schema):
    document: ConsentDocument
    recorded: ConsentRecord | None
    can_chat: bool


class ConsentIn(Schema):
    version: str
    allow_research_use: bool
    allow_training_use: bool


class ChatSummary(Schema):
    """One of the signed-in user's own live chats."""

    id: int
    title: str
    status: ConversationStatus
    created_at: datetime
    last_activity_at: datetime
    turn_count: int


class ChatList(Schema):
    items: list[ChatSummary]


class ChatMessageIn(Schema):
    text: str = Field(min_length=1)


class ChatEventUserTurn(Schema):
    type: Literal["user_turn"] = "user_turn"
    turn: TurnPublic


class ChatEventRedFlag(Schema):
    """Sent before the first delta when the red-flag check matched the message."""

    type: Literal["red_flag"] = "red_flag"
    items: list[EmergencyGuidance]


class ChatEventDelta(Schema):
    type: Literal["delta"] = "delta"
    text: str


class ChatEventDone(Schema):
    """The stored answer. Its text replaces the deltas. The text is empty when
    the model gave no answer."""

    type: Literal["done"] = "done"
    turn: TurnPublic


class ChatEventError(Schema):
    type: Literal["error"] = "error"
    message: str


ChatEvent = ChatEventUserTurn | ChatEventRedFlag | ChatEventDelta | ChatEventDone | ChatEventError
