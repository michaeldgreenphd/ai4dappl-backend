"""Consent text and the consent rules.

Hard rule: a user cannot start or continue a chat without a recorded consent
for the current consent version that allows research use. Do not weaken this
check without written approval from the researchers.
"""

import re
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ConsentBasis
from app.models import Consent, User
from app.schemas.public import ConsentDocument

FILE_PATTERN = re.compile(r"^v(\d+(?:\.\d+)*)\.ya?ml$")


class ConsentRequiredError(Exception):
    """The user has not agreed to the current consent version for research use."""


@lru_cache(maxsize=4)
def load_consent_document(directory: Path) -> ConsentDocument:
    """Load the highest-numbered consent file in the directory."""
    candidates = [
        (tuple(int(part) for part in match.group(1).split(".")), path)
        for path in directory.iterdir()
        if (match := FILE_PATTERN.match(path.name))
    ]
    if not candidates:
        raise FileNotFoundError(f"No consent file in {directory}")
    path = max(candidates)[1]
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key in ("intro", "research_use_statement", "training_use_statement"):
        raw[key] = " ".join(str(raw[key]).split())
    for section in raw["sections"]:
        section["body"] = " ".join(str(section["body"]).split())
    return ConsentDocument.model_validate(raw)


def latest_consent(db: Session, user: User) -> Consent | None:
    """The user's most recent consent as a tester, whatever its version."""
    return db.scalar(
        select(Consent)
        .where(Consent.user_id == user.id, Consent.basis == ConsentBasis.TESTER_CONSENT)
        .order_by(Consent.created_at.desc(), Consent.id.desc())
        .limit(1)
    )


def consent_allows_chat(consent: Consent | None, current_version: str) -> bool:
    return consent is not None and consent.version == current_version and consent.allow_research_use


def require_chat_consent(db: Session, user: User, current_version: str) -> Consent:
    """Return the consent that permits chat, or raise ConsentRequiredError."""
    consent = latest_consent(db, user)
    if not consent_allows_chat(consent, current_version):
        raise ConsentRequiredError
    assert consent is not None
    return consent
