from fastapi import APIRouter

from app.auth.deps import AppSettings, DbSession
from app.branding import PRODUCT_NAME
from app.chat.consent import load_consent_document
from app.schemas.public import MetaOut
from app.taxonomy.loader import get_live_version

router = APIRouter(tags=["meta"])


@router.get("/meta", response_model=MetaOut, summary="Login mode and current versions")
def get_meta(db: DbSession, settings: AppSettings) -> MetaOut:
    """Public. The frontend uses it for the open login banner and the build guard."""
    from app.main import API_VERSION

    live = get_live_version(db)
    try:
        consent_version: str | None = load_consent_document(settings.consent_dir).version
    except FileNotFoundError:
        consent_version = None
    return MetaOut(
        product=PRODUCT_NAME,
        api_version=API_VERSION,
        environment=settings.app_env,
        auth_mode=settings.auth_mode,
        open_login=settings.open_login,
        consent_version=consent_version,
        taxonomy_version=live.version if live else None,
    )


@router.get("/health", summary="Liveness check")
def health() -> dict[str, str]:
    return {"status": "ok"}
