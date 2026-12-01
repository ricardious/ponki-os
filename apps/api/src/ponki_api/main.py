"""FastAPI application factory.

``create_app`` never touches the network or the database, so importing ``ponki_api.main``
is safe in Cloudflare Workers and in tests. The PostgreSQL ``RepositoryFactory`` is wired
by the integration step; without one, data endpoints answer 503 SERVICE_UNAVAILABLE and
``/api/v1/status`` reports ``database: unavailable``.
"""

from fastapi import FastAPI

from ponki_api.errors import install_error_handlers
from ponki_api.middleware import middleware_stack
from ponki_api.repositories.interfaces import RepositoryFactory
from ponki_api.routes import ROUTERS
from ponki_api.settings import Settings, docs_enabled_from_os
from ponki_contracts import CONTRACTS_VERSION

DESCRIPTION = """
PonkiOS control-plane API (Phase 1).

* Auth: `Authorization: Bearer <pka_… | pkw_…>` on every route except `/health`.
* Errors: `{"error": {"code", "message", "request_id", "details"}}`.
* Every response carries `X-Request-ID`.
"""


def create_app(
    settings: Settings | None = None,
    repository_factory: RepositoryFactory | None = None,
) -> FastAPI:
    """Build the app.

    ``settings=None`` loads them lazily per isolate from the Workers ``env`` binding or the
    process environment on the first authenticated request. Interactive docs are disabled
    unless explicitly enabled for local development (ADR-0005).
    """
    docs = settings.enable_docs if settings is not None else docs_enabled_from_os()
    app = FastAPI(
        title="PonkiOS API",
        version=CONTRACTS_VERSION,
        description=DESCRIPTION,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.settings = settings
    app.state.repository_factory = repository_factory
    install_error_handlers(app)
    for middleware, options in middleware_stack():
        app.add_middleware(middleware, **options)
    for router in ROUTERS:
        app.include_router(router)
    return app


app = create_app()
