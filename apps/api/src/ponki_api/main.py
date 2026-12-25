"""FastAPI application factory.

``create_app`` never touches the network or the database, so importing ``ponki_api.main``
is safe in Cloudflare Workers and in tests. Deployable apps wired to PostgreSQL live in
``ponki_api.asgi``. Without a repository factory, data endpoints answer 503
SERVICE_UNAVAILABLE and ``/api/v1/status`` reports ``database: unavailable``.
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from fastapi import FastAPI, Request

from ponki_api.errors import install_error_handlers
from ponki_api.middleware import middleware_stack
from ponki_api.repositories.interfaces import RepositoryFactory
from ponki_api.routes import ROUTERS
from ponki_api.settings import (
    Settings,
    cors_origins_from_os,
    docs_enabled_from_os,
)
from ponki_contracts import CONTRACTS_VERSION

DESCRIPTION = """
PonkiOS control-plane API (Phase 1).

* Auth: `Authorization: Bearer <pka_… | pks_… | pkw_…>` on every route except
  `/health` and the exchange of a one-use login code.
* Errors: `{"error": {"code", "message", "request_id", "details"}}`.
* Every response carries `X-Request-ID`.
"""


def create_app(
    settings: Settings | None = None,
    repository_factory: RepositoryFactory | None = None,
    *,
    request_repository_factory: Callable[[Request], RepositoryFactory | None] | None = None,
    lifespan: Callable[[FastAPI], AbstractAsyncContextManager[None]] | None = None,
) -> FastAPI:
    """Build the app.

    ``repository_factory`` is a process-wide factory (CPython pool).
    ``request_repository_factory`` resolves one per request instead (Cloudflare Workers,
    where the Hyperdrive binding only exists in the request's ``env``). ``lifespan`` opens
    and closes process resources such as the pool.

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
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.repository_factory = repository_factory
    app.state.request_repository_factory = request_repository_factory
    cors_origins = settings.cors_origins if settings is not None else cors_origins_from_os()
    install_error_handlers(app)
    for middleware, options in middleware_stack(cors_origins=cors_origins):
        app.add_middleware(middleware, **options)
    for router in ROUTERS:
        app.include_router(router)
    return app


app = create_app()
