"""Check upload drafts for PHI and save them as conversations."""

from collections.abc import Iterable

from sqlalchemy.orm import Session

from app.enums import ConsentBasis, ConversationSource, ConversationStatus, PhiStatus, TurnRole
from app.models import Consent, Conversation, Turn, User
from app.safety.hits import record_red_flag_hits
from app.safety.red_flags import RedFlagRules
from app.schemas.admin import (
    ConversationChecked,
    ConversationDraft,
    PhiFinding,
    TurnChecked,
    UploadIn,
)
from app.uploads.parsing import ParsedTurn, default_title
from app.uploads.phi import find_phi, redact_all

# Version label of the statement that an uploader confirms. See consent/ for the
# consent text that testers see; an upload has no tester to ask.
UPLOAD_ATTESTATION_VERSION = "upload-1"

RESOLUTION_STATUS = {
    "none": PhiStatus.CLEAN,
    "redacted": PhiStatus.REDACTED,
    "confirmed_synthetic": PhiStatus.CONFIRMED_SYNTHETIC,
    "confirmed_deidentified": PhiStatus.CONFIRMED_DEIDENTIFIED,
}
CONFIRMING_RESOLUTIONS = {"confirmed_synthetic", "confirmed_deidentified"}


class UploadError(ValueError):
    """The upload breaks a rule. The message is safe to show to the uploader."""


def check_drafts(
    drafts: Iterable[ConversationDraft], rules: RedFlagRules, *, redact: bool = False
) -> tuple[list[ConversationChecked], int]:
    """Run the PHI check on every title and turn. Returns the checked drafts and
    the number of findings. With redact=True the findings are replaced first."""
    allowed = rules.public_contacts()

    def check(text: str) -> tuple[str, list[PhiFinding]]:
        if redact:
            text = redact_all(text, allowed_values=allowed)
        findings = [
            PhiFinding(
                kind=finding.kind,
                label=finding.label,
                start=finding.start,
                end=finding.end,
                text=finding.text,
            )
            for finding in find_phi(text, allowed_values=allowed)
        ]
        return text, findings

    checked: list[ConversationChecked] = []
    total = 0
    for draft in drafts:
        # A finding in the title blocks the save like any other finding.
        title, title_findings = check(draft.title)
        total += len(title_findings)
        turns: list[TurnChecked] = []
        for turn in draft.turns:
            text, findings = check(turn.text)
            total += len(findings)
            turns.append(TurnChecked(role=turn.role, text=text, findings=findings))
        checked.append(
            ConversationChecked(
                title=title,
                title_findings=title_findings,
                source_model_label=draft.source_model_label,
                turns=turns,
            )
        )
    return checked, total


def save_upload(
    db: Session, body: UploadIn, uploader: User, rules: RedFlagRules, findings_count: int
) -> tuple[list[Conversation], PhiStatus]:
    """Store the conversations. The caller has already run the PHI check and
    refused a save with findings that the uploader did not confirm."""
    if findings_count and body.phi_resolution not in CONFIRMING_RESOLUTIONS:
        raise UploadError("The PHI check found something, so the upload cannot be saved yet.")
    status = RESOLUTION_STATUS[body.phi_resolution]

    consent = Consent(
        user_id=uploader.id,
        version=UPLOAD_ATTESTATION_VERSION,
        basis=ConsentBasis.UPLOADER_ATTESTATION,
        allow_research_use=body.allow_research_use,
        allow_training_use=body.allow_training_use,
    )
    db.add(consent)
    saved: list[Conversation] = []
    for draft in body.conversations:
        turns = [ParsedTurn(TurnRole(turn.role), turn.text.strip()) for turn in draft.turns]
        title = " ".join(draft.title.split())[:200] or default_title(turns)
        conversation = Conversation(
            source=ConversationSource.UPLOADED,
            title=title,
            created_by_id=uploader.id,
            source_model_label=(draft.source_model_label or "").strip()[:120] or None,
            consent=consent,
            phi_status=status,
            phi_findings_count=findings_count,
            upload_format=body.upload_format,
            status=ConversationStatus.CLOSED,
        )
        db.add(conversation)
        for index, turn in enumerate(turns):
            conversation.turns.append(Turn(index=index, role=turn.role, text=turn.text))
        db.flush()
        # The red-flag check also runs on uploaded user turns, so that reviewers
        # see which uploads describe a possible emergency.
        for row in conversation.turns:
            record_red_flag_hits(db, row, rules)
        saved.append(conversation)
    db.flush()
    return saved, status
