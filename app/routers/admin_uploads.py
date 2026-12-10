"""Upload transcripts: parse, check for PHI, save."""

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse

from app.auth.deps import AdminUser, AppSettings, DbSession
from app.safety.deps import Rules
from app.schemas.admin import (
    CheckIn,
    ConversationDraft,
    ParseIn,
    ParseOut,
    TurnDraft,
    UploadBlocked,
    UploadIn,
    UploadOut,
)
from app.uploads.parsing import ParseError, parse_upload
from app.uploads.service import CONFIRMING_RESOLUTIONS, check_drafts, save_upload

router = APIRouter(prefix="/admin/uploads", tags=["admin: uploads"])


@router.post("/parse", response_model=ParseOut, summary="Parse a transcript for preview")
def parse(body: ParseIn, settings: AppSettings, rules: Rules, _admin: AdminUser) -> ParseOut:
    """Reads a JSON, CSV or pasted-text transcript and runs the PHI check on it.
    Stores nothing."""
    try:
        result = parse_upload(body.format, body.content, max_chars=settings.max_upload_chars)
    except ParseError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    drafts = [
        ConversationDraft(
            title=conversation.title,
            source_model_label=conversation.source_model_label,
            turns=[TurnDraft(role=turn.role, text=turn.text) for turn in conversation.turns],
        )
        for conversation in result.conversations
    ]
    checked, count = check_drafts(drafts, rules)
    return ParseOut(conversations=checked, findings_count=count, warnings=result.warnings)


@router.post("/check", response_model=ParseOut, summary="Run the PHI check on edited drafts")
def check(body: CheckIn, rules: Rules, _admin: AdminUser) -> ParseOut:
    """Runs the PHI check again after the uploader edited the text. With
    redact=true the backend first replaces every finding with a marker such as
    [REDACTED NAME]. Stores nothing."""
    checked, count = check_drafts(body.conversations, rules, redact=body.redact)
    return ParseOut(conversations=checked, findings_count=count)


@router.post(
    "",
    response_model=UploadOut,
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_409_CONFLICT: {"model": UploadBlocked}},
    summary="Save an upload",
)
def save(
    body: UploadIn, db: DbSession, settings: AppSettings, rules: Rules, admin: AdminUser
) -> UploadOut | JSONResponse:
    """Runs the PHI check on the text it receives. When the check finds
    something, the save fails with 409 unless the uploader confirms that the text
    is synthetic or de-identified. Redacting must remove the findings first."""
    if not body.allow_research_use:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Confirm that these conversations may be used for research. "
            "Without that confirmation the upload cannot be saved.",
        )
    total_chars = sum(len(turn.text) for draft in body.conversations for turn in draft.turns)
    if total_chars > settings.max_upload_chars:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The upload has {total_chars:,} characters. The limit is "
            f"{settings.max_upload_chars:,}. Split it into smaller uploads.",
        )

    checked, count = check_drafts(body.conversations, rules)
    if count and body.phi_resolution not in CONFIRMING_RESOLUTIONS:
        blocked = UploadBlocked(
            message=(
                f"The PHI check found {count} possible "
                f"{'identifier' if count == 1 else 'identifiers'}. Redact the text, or confirm "
                "that the text is synthetic or de-identified, and save again."
            ),
            findings_count=count,
            conversations=checked,
        )
        return JSONResponse(blocked.model_dump(mode="json"), status.HTTP_409_CONFLICT)

    saved, phi_status = save_upload(db, body, admin, rules, count)
    db.commit()
    return UploadOut(
        conversation_ids=[conversation.id for conversation in saved], phi_status=phi_status
    )
