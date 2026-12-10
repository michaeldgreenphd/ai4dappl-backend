"""One module per API area. ROUTERS lists them for the app factory."""

from app.routers import (
    admin_conversations,
    admin_overview,
    admin_taxonomy,
    admin_uploads,
    auth,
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
    admin_overview.router,
    admin_uploads.router,
    admin_conversations.router,
    admin_taxonomy.router,
]
