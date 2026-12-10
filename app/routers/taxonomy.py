from fastapi import APIRouter, HTTPException, status

from app.auth.deps import DbSession, LabelerUser
from app.schemas.public import TaxonomyOut
from app.serializers import taxonomy_out
from app.taxonomy.loader import get_live_version

router = APIRouter(prefix="/taxonomy", tags=["taxonomy"])


@router.get("", response_model=TaxonomyOut, summary="The live taxonomy version")
def get_taxonomy(db: DbSession, _user: LabelerUser) -> TaxonomyOut:
    live = get_live_version(db)
    if live is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No taxonomy version is loaded. Run make seed."
        )
    return taxonomy_out(live)
