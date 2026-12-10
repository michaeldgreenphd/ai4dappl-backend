"""One module per API area. ROUTERS lists them for the app factory."""

from app.routers import (
    admin_conversations,
    admin_exports,
    admin_models,
    admin_overview,
    admin_results,
    admin_taxonomy,
    admin_uploads,
    auth,
    chat,
    consent,
    conversations,
    export_api,
    meta,
    proposals,
    review,
    taxonomy,
)

ROUTERS = [
    meta.router,
    auth.router,
    taxonomy.router,
    conversations.router,
    proposals.router,
    review.router,
    consent.router,
    chat.router,
    admin_overview.router,
    admin_uploads.router,
    admin_conversations.router,
    admin_taxonomy.router,
    admin_models.router,
    admin_results.router,
    admin_exports.router,
    export_api.router,
]
