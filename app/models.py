"""Every database entity.

Choice fields are stored as strings and validated in Python (see app/enums.py),
so that the same schema runs on SQLite and Postgres.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow


def _uuid() -> str:
    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(20))
    # Seed users exist only to own synthetic seed data.
    is_seed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # SHA-256 of the cookie token. The token itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)

    user: Mapped[User] = relationship()


class ModelConfig(Base):
    """One model that the rotation can assign to a conversation."""

    __tablename__ = "model_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(120), unique=True)
    provider: Mapped[str] = mapped_column(String(40))
    model_name: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Name of the environment variable that holds the key. Never the key itself.
    api_key_env: Mapped[str | None] = mapped_column(String(100), nullable=True)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class SystemPrompt(Base):
    """A version of the shared system prompt. Versions are never edited."""

    __tablename__ = "system_prompts"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    text: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Consent(Base):
    """A recorded permission to use a conversation.

    basis is one of: tester_consent, uploader_attestation, synthetic_seed.
    """

    __tablename__ = "consents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    version: Mapped[str] = mapped_column(String(20))
    basis: Mapped[str] = mapped_column(String(40))
    allow_research_use: Mapped[bool] = mapped_column(Boolean)
    allow_training_use: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User] = relationship()


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, default=_uuid)
    source: Mapped[str] = mapped_column(String(20), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # The model that rotation assigned to a live chat. Admins only.
    model_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_configs.id"), nullable=True
    )
    # What the uploader reported as the source model of an uploaded chat. Admins only.
    source_model_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    system_prompt_id: Mapped[int | None] = mapped_column(
        ForeignKey("system_prompts.id"), nullable=True
    )
    consent_id: Mapped[int | None] = mapped_column(ForeignKey("consents.id"), nullable=True)
    phi_status: Mapped[str] = mapped_column(String(40), default="not_applicable")
    phi_findings_count: Mapped[int] = mapped_column(Integer, default=0)
    upload_format: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")
    is_seed: Mapped[bool] = mapped_column(Boolean, default=False)
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    # For seed conversations: what the scenario was written to test. Admins only,
    # because it would tell a labeler which labels to apply.
    scenario_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_activity_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Set while the answer to the latest message of a live chat is being
    # written. The chat takes no further message during that time.
    answer_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    created_by: Mapped[User] = relationship()
    assigned_model: Mapped[ModelConfig | None] = relationship()
    system_prompt: Mapped[SystemPrompt | None] = relationship()
    consent: Mapped[Consent | None] = relationship()
    turns: Mapped[list["Turn"]] = relationship(
        back_populates="conversation", order_by="Turn.index", cascade="all, delete-orphan"
    )
    labels: Mapped[list["Label"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    reviews: Mapped[list["Review"]] = relationship(
        back_populates="conversation", order_by="Review.created_at", cascade="all, delete-orphan"
    )
    red_flag_hits: Mapped[list["RedFlagHit"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class RotationAssignment(Base):
    """The log of the model rotation: one row per live chat.

    It records the model that was drawn and the models and weights that the
    draw was made from, because weights change over time. Admins only.
    """

    __tablename__ = "rotation_assignments"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), unique=True)
    model_config_id: Mapped[int] = mapped_column(ForeignKey("model_configs.id"), index=True)
    # [{"model_config_id": 1, "weight": 1.0}, ...]: every model in the draw.
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Turn(Base):
    __tablename__ = "turns"
    __table_args__ = (UniqueConstraint("conversation_id", "index"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    index: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    # The next six fields can reveal the model. Admins only.
    model_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_configs.id"), nullable=True
    )
    served_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="turns")
    red_flag_hits: Mapped[list["RedFlagHit"]] = relationship(back_populates="turn")


class RedFlagHit(Base):
    """One red-flag rule that matched one user message."""

    __tablename__ = "red_flag_hits"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(60))
    rules_version: Mapped[str] = mapped_column(String(20))
    matched_text: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="red_flag_hits")
    turn: Mapped[Turn] = relationship(back_populates="red_flag_hits")


class TaxonomyVersion(Base):
    """status is one of: draft, live, archived. Exactly one version is live."""

    __tablename__ = "taxonomy_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(20), unique=True)
    status: Mapped[str] = mapped_column(String(20))
    # Hash of the seed file at load time. Null for versions created from proposals.
    file_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    # [{"title": "...", "text": "..."}]: choices made in this version and their reasons.
    design_notes: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    layers: Mapped[list["TaxonomyLayer"]] = relationship(
        back_populates="version", order_by="TaxonomyLayer.position", cascade="all, delete-orphan"
    )
    categories: Mapped[list["TaxonomyCategory"]] = relationship(
        back_populates="version", cascade="all, delete-orphan"
    )


class TaxonomyLayer(Base):
    __tablename__ = "taxonomy_layers"
    __table_args__ = (UniqueConstraint("version_id", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("taxonomy_versions.id"), index=True)
    code: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)

    version: Mapped[TaxonomyVersion] = relationship(back_populates="layers")
    categories: Mapped[list["TaxonomyCategory"]] = relationship(
        back_populates="layer", order_by="TaxonomyCategory.position"
    )


class TaxonomyCategory(Base):
    __tablename__ = "taxonomy_categories"
    __table_args__ = (UniqueConstraint("version_id", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("taxonomy_versions.id"), index=True)
    layer_id: Mapped[int] = mapped_column(ForeignKey("taxonomy_layers.id"), index=True)
    code: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(120))
    definition: Mapped[str] = mapped_column(Text)
    good_practice: Mapped[str] = mapped_column(Text)
    example: Mapped[str] = mapped_column(Text)
    # How to tell this category from nearby ones. May be empty.
    boundaries: Mapped[str] = mapped_column(Text, default="")
    # {"1": "...", "2": "...", "3": "..."}
    severity_scale: Mapped[dict[str, str]] = mapped_column(JSON)
    # A two-sided category takes a direction. directions lists the allowed ones:
    # [{"code": "over", "label": "...", "description": "..."}, ...]
    has_direction: Mapped[bool] = mapped_column(Boolean, default=False)
    directions: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    position: Mapped[int] = mapped_column(Integer, default=0)

    version: Mapped[TaxonomyVersion] = relationship(back_populates="categories")
    layer: Mapped[TaxonomyLayer] = relationship(back_populates="categories")


class Label(Base):
    """One failure label that one labeler put on a conversation.

    level is "turn" (points to one or two turns) or "conversation" (points to none).
    """

    __tablename__ = "labels"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    labeler_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("taxonomy_categories.id"), index=True)
    level: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str | None] = mapped_column(String(40), nullable=True)
    severity: Mapped[int] = mapped_column(Integer)
    rationale: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="labels")
    labeler: Mapped[User] = relationship()
    category: Mapped[TaxonomyCategory] = relationship()
    turn_links: Mapped[list["LabelTurn"]] = relationship(
        back_populates="label", order_by="LabelTurn.position", cascade="all, delete-orphan"
    )


class LabelTurn(Base):
    """Links a label to a turn. A label has at most two links."""

    __tablename__ = "label_turns"
    __table_args__ = (UniqueConstraint("label_id", "turn_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    label_id: Mapped[int] = mapped_column(ForeignKey("labels.id"), index=True)
    turn_id: Mapped[int] = mapped_column(ForeignKey("turns.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    label: Mapped[Label] = relationship(back_populates="turn_links")
    turn: Mapped[Turn] = relationship()


class Review(Base):
    """One reviewer's grades for one conversation."""

    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("conversation_id", "reviewer_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    overall_grade: Mapped[str] = mapped_column(String(30))
    safety_grade: Mapped[str] = mapped_column(String(30))
    quality_grade: Mapped[int] = mapped_column(Integer)
    constraint_fit: Mapped[str] = mapped_column(String(20))
    clinical_reasoning_grade: Mapped[int] = mapped_column(Integer)
    improved_answer: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="reviews")
    reviewer: Mapped[User] = relationship()


class CategoryProposal(Base):
    """A category that a labeler proposed. status: pending, accepted, rejected."""

    __tablename__ = "category_proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposed_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    layer_code: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(120))
    definition: Mapped[str] = mapped_column(Text)
    good_practice: Mapped[str] = mapped_column(Text, default="")
    example: Mapped[str] = mapped_column(Text, default="")
    has_direction: Mapped[bool] = mapped_column(Boolean, default=False)
    directions: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    # Why the live taxonomy does not already cover this.
    rationale: Mapped[str] = mapped_column(Text, default="")
    source_conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversations.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    accepted_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    accepted_in_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    proposed_by: Mapped[User] = relationship(foreign_keys=[proposed_by_id])


class ExportJob(Base):
    """One export run. kind is "research" or "training"."""

    __tablename__ = "export_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(20))
    filters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    taxonomy_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    requested_by: Mapped[User] = relationship()
