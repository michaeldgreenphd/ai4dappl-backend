"""Figures for the admin pages: agreement between reviewers."""

from fastapi import APIRouter

from app.auth.deps import AdminUser, DbSession
from app.review.agreement import build_agreement
from app.schemas.admin import AgreementOut

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/agreement", response_model=AgreementOut, summary="Agreement between reviewers")
def agreement(db: DbSession, admin: AdminUser, include_seed: bool = False) -> AgreementOut:
    """Percent agreement and Cohen's kappa per failure category, over the
    conversations that have two reviews. `include_seed` adds the synthetic
    seed conversations, which are left out by default."""
    return build_agreement(db, include_seed=include_seed)
