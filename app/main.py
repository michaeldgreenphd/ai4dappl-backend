"""The app factory."""

import random

from fastapi import FastAPI

from app.auth.provider import get_auth_provider
from app.branding import PRODUCT_NAME
from app.config import Settings, check_startup, get_settings
from app.db import make_engine, make_session_factory
from app.export.records import ExportRecord
from app.providers.registry import ProviderRegistry
from app.routers import ROUTERS

API_VERSION = "0.1.0"
API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # Refuses open login in production. See app/config.py.
    check_startup(settings)

    app = FastAPI(
        title=f"{PRODUCT_NAME} API",
        version=API_VERSION,
        description=(
            f"API of {PRODUCT_NAME}, a research platform for patient-facing medical AI. "
            "A research tool, not a clinical service."
        ),
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.auth_provider = get_auth_provider(settings)
    # The chat service gets its adapters and its random source from here, so
    # that tests can replace both.
    app.state.providers = ProviderRegistry(settings)
    app.state.rng = random.Random()

    for router in ROUTERS:
        app.include_router(router, prefix=API_PREFIX)

    # StreamingResponse has no JSON response model. Register the schema of a
    # single line in the same document served at /openapi.json and used by CI.
    schemas = app.openapi()["components"]["schemas"]
    record = ExportRecord.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    definitions = record.pop("$defs")
    definitions["ExportRecord"] = record
    for name, schema in definitions.items():
        if schemas.setdefault(name, schema) != schema:
            raise ValueError(f"Conflicting OpenAPI definition for {name}")
    return app
