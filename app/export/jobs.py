"""Export jobs: which conversations an export may contain, and the JSONL file.

Consent rules. Do not weaken them without written approval from the researchers.

- A conversation without a consent record is never exported.
- Every export needs research use on the consent record of the conversation.
- A training export also needs training use on that record.
- A tester can withdraw a permission by recording a new answer. A withdrawal
  also removes the tester's earlier conversations: a conversation is left out
  when the tester recorded, after the consent of that conversation, an answer
  that denies the permission. A later answer that grants the permission again
  does not bring those conversations back.
- The rules are applied twice: when the file is written, and again each time
  the file is read. A record is therefore left out of a download when its
  permission was withdrawn after the file was written. A copy that someone
  downloaded earlier cannot be changed.

An export contains uploaded conversations and live chats that have ended. A
live chat that is still open is incomplete, so it is left out.
"""

import json
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import ColumnElement, Select, exists, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from app.config import Settings
from app.db import utcnow
from app.enums import ConsentBasis, ExportKind
from app.export.records import build_record
from app.models import Consent, Conversation, ExportJob, Label, Review, TaxonomyCategory, User
from app.review.queue import ready_for_review
from app.safety.red_flags import RedFlagRules
from app.schemas.admin import ExportIn, ExportJobOut
from app.taxonomy.loader import get_live_version

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"


def consent_conditions(kind: ExportKind) -> list[ColumnElement[bool]]:
    """Filters on Conversation joined to its Consent. See the module text."""
    later = aliased(Consent)
    if kind == ExportKind.TRAINING:
        granted = [Consent.allow_research_use.is_(True), Consent.allow_training_use.is_(True)]
        denied_later = later.allow_training_use.is_(False)
    else:
        granted = [Consent.allow_research_use.is_(True)]
        denied_later = later.allow_research_use.is_(False)
    withdrawn = exists().where(
        later.user_id == Consent.user_id,
        later.basis == ConsentBasis.TESTER_CONSENT,
        later.id > Consent.id,
        denied_later,
    )
    return [*granted, or_(Consent.basis != ConsentBasis.TESTER_CONSENT, ~withdrawn)]


def allowed_conversations(kind: ExportKind) -> Select[Conversation]:
    """Every conversation whose consent allows this kind of export. The inner
    join drops conversations without a consent record."""
    return (
        select(Conversation)
        .join(Consent, Conversation.consent_id == Consent.id)
        .where(*consent_conditions(kind))
    )


def export_query(settings: Settings, request: ExportIn) -> Select[Conversation]:
    query = (
        allowed_conversations(request.kind)
        .where(
            ready_for_review(settings),
            Conversation.source.in_([str(source) for source in request.sources]),
        )
        .order_by(Conversation.id)
    )
    if not request.include_seed:
        query = query.where(Conversation.is_seed.is_(False))
    if request.reviewed_only:
        query = query.where(exists().where(Review.conversation_id == Conversation.id))
    return query


def job_out(job: ExportJob) -> ExportJobOut:
    return ExportJobOut(
        id=job.id,
        kind=ExportKind(job.kind),
        status=job.status,
        filters=job.filters,
        record_count=job.record_count,
        taxonomy_version=job.taxonomy_version,
        requested_by=job.requested_by.username,
        error=job.error,
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


def file_name(job: ExportJob) -> str:
    return f"export-{job.id:05d}-{job.kind}.jsonl"


def job_file(settings: Settings, job: ExportJob) -> Path | None:
    """The file of a completed job, or None when there is none on the server."""
    if job.status != STATUS_COMPLETED or not job.file_path:
        return None
    # Only the file name is stored, so a row cannot point outside the export directory.
    path = settings.export_dir / Path(job.file_path).name
    return path if path.is_file() else None


def run_export(
    db: Session, settings: Settings, rules: RedFlagRules, user: User, request: ExportIn
) -> ExportJob:
    """Write the export file and record the job. The work happens inside the
    request: the data of two researchers is small enough for that."""
    live = get_live_version(db)
    job = ExportJob(
        requested_by_id=user.id,
        kind=str(request.kind),
        filters={
            "include_seed": request.include_seed,
            "reviewed_only": request.reviewed_only,
            "sources": sorted(str(source) for source in request.sources),
        },
        taxonomy_version=live.version if live else None,
    )
    db.add(job)
    db.flush()

    query = export_query(settings, request).options(
        selectinload(Conversation.consent),
        selectinload(Conversation.turns),
        selectinload(Conversation.red_flag_hits),
        selectinload(Conversation.reviews).selectinload(Review.reviewer),
        selectinload(Conversation.labels)
        .selectinload(Label.category)
        .selectinload(TaxonomyCategory.layer),
        selectinload(Conversation.labels).selectinload(Label.turn_links),
    )
    name = file_name(job)
    try:
        settings.export_dir.mkdir(parents=True, exist_ok=True)
        count = 0
        with (settings.export_dir / name).open("w", encoding="utf-8") as handle:
            for conversation in db.scalars(query):
                record = build_record(conversation, request.kind, rules)
                handle.write(json.dumps(record.model_dump(mode="json"), ensure_ascii=False))
                handle.write("\n")
                count += 1
    except OSError as error:
        job.status = STATUS_FAILED
        job.error = f"The export file could not be written: {error.strerror or error}"
    else:
        job.status = STATUS_COMPLETED
        job.record_count = count
        job.file_path = name
    job.completed_at = utcnow()
    db.commit()
    return job


def read_records(db: Session, path: Path, kind: ExportKind) -> Iterator[str]:
    """Yield the lines of an export file whose conversations may still be
    exported. The consent rules are applied again here, so a record whose
    permission was withdrawn after the file was written is left out. A record
    whose conversation no longer exists is left out too."""
    allowed = set(
        db.scalars(
            select(Conversation.public_id)
            .join(Consent, Conversation.consent_id == Consent.id)
            .where(*consent_conditions(kind))
        )
    )

    def lines() -> Iterator[str]:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip() and json.loads(line)["conversation_id"] in allowed:
                    yield line

    return lines()
