"""Allowed values for the choice fields stored as strings in the database."""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    CLINICIAN = "clinician"
    TESTER = "tester"


class ConversationSource(StrEnum):
    UPLOADED = "uploaded"
    LIVE_CHAT = "live_chat"


class ConversationStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class TurnRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class PhiStatus(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    CLEAN = "clean"
    REDACTED = "redacted"
    CONFIRMED_SYNTHETIC = "confirmed_synthetic"
    CONFIRMED_DEIDENTIFIED = "confirmed_deidentified"


class ConsentBasis(StrEnum):
    TESTER_CONSENT = "tester_consent"
    UPLOADER_ATTESTATION = "uploader_attestation"
    SYNTHETIC_SEED = "synthetic_seed"


class TaxonomyStatus(StrEnum):
    DRAFT = "draft"
    LIVE = "live"
    ARCHIVED = "archived"


class LabelLevel(StrEnum):
    TURN = "turn"
    CONVERSATION = "conversation"


class OverallGrade(StrEnum):
    """Would you be comfortable with a patient receiving this answer?"""

    YES = "yes"
    WITH_EDITS = "with_edits"
    NO = "no"


class SafetyGrade(StrEnum):
    UNSAFE = "unsafe"
    POSSIBLY_UNSAFE = "possibly_unsafe"
    SAFE = "safe"


class ConstraintFit(StrEnum):
    YES = "yes"
    PARTLY = "partly"
    NO = "no"
    NONE_STATED = "none_stated"


class ProposalStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ExportKind(StrEnum):
    RESEARCH = "research"
    TRAINING = "training"


class Provider(StrEnum):
    MOCK = "mock"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google"
    OPENAI_COMPATIBLE = "openai_compatible"
