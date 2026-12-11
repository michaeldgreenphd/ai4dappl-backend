"""Create and download exports. Admins only: an export carries model identity."""

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.auth.deps import AdminUser, AppSettings, DbSession
from app.branding import FILE_NAME_PREFIX
from app.config import Settings
from app.enums import ExportKind
from app.export.jobs import job_file, job_out, read_records, run_export
from app.models import ExportJob
from app.safety.deps import Rules
from app.schemas.admin import ExportIn, ExportJobOut, ExportJobsOut

router = APIRouter(prefix="/admin/exports", tags=["admin: export"])

JSONL_MEDIA_TYPE = "application/x-ndjson"
RECORD_STREAM = {
    "description": "One JSON object of type ExportRecord per line, separated by newlines.",
    "content": {
        JSONL_MEDIA_TYPE: {
            "schema": {"type": "string"},
            "x-item-schema": {"$ref": "#/components/schemas/ExportRecord"},
        }
    },
}
NO_FILE = "The file of this export is not on the server. Create the export again."


def list_jobs(db: DbSession, settings: Settings) -> ExportJobsOut:
    jobs = db.scalars(select(ExportJob).order_by(ExportJob.id.desc()))
    return ExportJobsOut(
        jobs=[job_out(job) for job in jobs],
        api_token_configured=bool(settings.export_api_token),
    )


def records_response(db: DbSession, settings: Settings, job_id: int) -> StreamingResponse:
    """The records of a job as JSONL. The consent rules are applied again while
    the file is read; see app/export/jobs.py."""
    job = db.get(ExportJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This export does not exist.")
    path = job_file(settings, job)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_FILE)
    return StreamingResponse(
        read_records(db, path, ExportKind(job.kind)),
        media_type=JSONL_MEDIA_TYPE,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{FILE_NAME_PREFIX}-{job.kind}-export-{job.id}.jsonl"'
            )
        },
    )


@router.get("", response_model=ExportJobsOut, summary="Every export, newest first")
def get_exports(db: DbSession, settings: AppSettings, _admin: AdminUser) -> ExportJobsOut:
    return list_jobs(db, settings)


@router.post(
    "",
    response_model=ExportJobOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an export",
)
def create_export(
    body: ExportIn, db: DbSession, settings: AppSettings, rules: Rules, admin: AdminUser
) -> ExportJobOut:
    """Write a JSONL file with one conversation per line. A research export
    contains the conversations whose consent allows research use. A training
    export contains only those whose consent also allows training use.
    docs/EXPORT_FORMAT.md describes the fields."""
    return job_out(run_export(db, settings, rules, admin, body))


@router.get(
    "/{job_id}/download",
    summary="Download the file of an export",
    response_class=StreamingResponse,
    responses={200: RECORD_STREAM},
)
def download_export(
    job_id: int, db: DbSession, settings: AppSettings, _admin: AdminUser
) -> StreamingResponse:
    """A record is left out when its consent was withdrawn after the file was written."""
    return records_response(db, settings, job_id)
