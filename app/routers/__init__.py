"""One module per API area. ROUTERS lists them for the app factory."""

from app.routers import admin_overview, auth, meta, taxonomy

ROUTERS = [
    meta.router,
    auth.router,
    taxonomy.router,
    admin_overview.router,
]
