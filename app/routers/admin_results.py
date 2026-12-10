"""Figures for the admin pages: failure counts and agreement between reviewers."""

from fastapi import APIRouter

from app.auth.deps import AdminUser, AppSettings, DbSession
from app.results.counts import build_results
from app.review.agreement import build_agreement
from app.safety.deps import Rules
from app.schemas.admin import AgreementOut, ResultsOut

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/results", response_model=ResultsOut, summary="Where the models fail")
def results(
    db: DbSession,
    settings: AppSettings,
    rules: Rules,
    _admin: AdminUser,
    include_seed: bool = False,
) -> ResultsOut:
    """Failure label counts by layer, by category, by direction and by model,
    the safety grades by model, and the red-flag hit rate in live chat.
    `include_seed` adds the synthetic seed conversations, which are left out by
    default."""
    return build_results(db, settings, rules, include_seed=include_seed)


@router.get("/agreement", response_model=AgreementOut, summary="Agreement between reviewers")
def agreement(db: DbSession, _admin: AdminUser, include_seed: bool = False) -> AgreementOut:
    """Percent agreement and Cohen's kappa per failure category, over the
    conversations that have two reviews. `include_seed` adds the synthetic
    seed conversations, which are left out by default."""
    return build_agreement(db, include_seed=include_seed)
