"""One module per API area. ROUTERS lists them for the app factory."""

from app.routers import (
    admin_conversations,
    admin_models,
    admin_overview,
    admin_taxonomy,
    admin_uploads,
    auth,
    chat,
    consent,
    conversations,
    meta,
    proposals,
    taxonomy,
)

ROUTERS = [
    meta.router,
    auth.router,
    taxonomy.router,
    conversations.router,
    proposals.router,
    consent.router,
    chat.router,
    admin_overview.router,
    admin_uploads.router,
    admin_conversations.router,
    admin_taxonomy.router,
    admin_models.router,
]
