"""The consent text and the signed-in user's recorded consent."""

from fastapi import APIRouter, HTTPException, status

from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.chat.consent import consent_allows_chat, latest_consent, load_consent_document
from app.config import Settings
from app.enums import ConsentBasis
from app.models import Consent, User
from app.schemas.public import ConsentIn, ConsentRecord, ConsentStatus

router = APIRouter(tags=["consent"])


def _status(db: DbSession, settings: Settings, user: User) -> ConsentStatus:
    document = load_consent_document(settings.consent_dir)
    consent = latest_consent(db, user)
    return ConsentStatus(
        document=document,
        recorded=ConsentRecord.model_validate(consent) if consent else None,
        can_chat=consent_allows_chat(consent, document.version),
    )


@router.get("/consent/current", response_model=ConsentStatus, summary="Consent text and status")
def get_consent(db: DbSession, settings: AppSettings, user: CurrentUser) -> ConsentStatus:
    """The current consent text, the user's latest recorded answer, and whether
    that answer permits chat."""
    return _status(db, settings, user)


@router.post("/consent", response_model=ConsentStatus, summary="Record a consent answer")
def record_consent(
    body: ConsentIn, db: DbSession, settings: AppSettings, user: CurrentUser
) -> ConsentStatus:
    """Each answer is a new record. To withdraw a permission, send the answer
    again with that permission set to false."""
    document = load_consent_document(settings.consent_dir)
    if body.version != document.version:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The consent text has changed. Read the current version and answer again.",
        )
    db.add(
        Consent(
            user_id=user.id,
            version=document.version,
            basis=ConsentBasis.TESTER_CONSENT,
            allow_research_use=body.allow_research_use,
            # Training use needs research use: without it nothing is recorded at all.
            allow_training_use=body.allow_research_use and body.allow_training_use,
        )
    )
    db.commit()
    return _status(db, settings, user)
