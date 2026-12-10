"""Read-only access to exports for scripts, behind the admin API token.

The token comes from the EXPORT_API_TOKEN environment variable. Without it the
routes answer 503, so that a server without a token never serves an export.
These routes only read. They carry model identity, like the admin routes.
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.deps import AppSettings, DbSession
from app.routers.admin_exports import JSONL_MEDIA_TYPE, list_jobs, records_response
from app.schemas.admin import ExportJobsOut

bearer = HTTPBearer(auto_error=False, description="The value of EXPORT_API_TOKEN.")


def require_export_token(
    settings: AppSettings,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    expected = settings.export_api_token
    if not expected:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The export route is switched off. EXPORT_API_TOKEN is not set on the server.",
        )
    given = credentials.credentials if credentials else ""
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Send the export token in the Authorization header: Bearer <token>.",
            headers={"WWW-Authenticate": "Bearer"},
        )


router = APIRouter(
    prefix="/export", tags=["export API"], dependencies=[Depends(require_export_token)]
)


@router.get("/jobs", response_model=ExportJobsOut, summary="Every export, newest first")
def get_jobs(db: DbSession, settings: AppSettings) -> ExportJobsOut:
    return list_jobs(db, settings)


@router.get(
    "/jobs/{job_id}/records",
    summary="The records of an export as JSONL",
    response_class=StreamingResponse,
    responses={200: {"content": {JSONL_MEDIA_TYPE: {}}, "description": "One record per line."}},
)
def get_records(job_id: int, db: DbSession, settings: AppSettings) -> StreamingResponse:
    """A record is left out when its consent was withdrawn after the file was written."""
    return records_response(db, settings, job_id)
