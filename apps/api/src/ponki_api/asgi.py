"""Deployable ASGI applications wired to PostgreSQL.

* Local / conventional hosting (CPython)::

      PONKI_DATABASE_URL=... uv run uvicorn ponki_api.asgi:create_local_app --factory

* Vercel: ``apps/api/src/index.py`` uses :func:`create_vercel_app` (ADR-0008).

* Cloudflare Python Workers: ``apps/api/src/worker.py`` uses :func:`create_workers_app`.

``ponki_api.main.create_app`` stays database-agnostic; this module only chooses the
``ConnectionProvider`` and builds the ``RepositoryFactory`` on top of it.
"""

import os
from collections.abc import Callable

from fastapi import FastAPI, Request

from ponki_api.connections import (
    DirectConnectionProvider,
    HyperdriveConnectionProvider,
    PoolConnectionProvider,
)
from ponki_api.main import create_app
from ponki_api.repositories.interfaces import ConnectionProvider, RepositoryFactory
from ponki_api.settings import Settings

ENV_DATABASE_URL = "PONKI_DATABASE_URL"
HYPERDRIVE_BINDING = "HYPERDRIVE"

FactoryBuilder = Callable[[ConnectionProvider], RepositoryFactory]


def postgres_factory(provider: ConnectionProvider) -> RepositoryFactory:
    """Build the asyncpg ``PostgresRepositoryFactory`` (PostgreSQL workstream).

    Imported lazily so the API package stays importable before that module is merged.
    """
    from ponki_api.repositories.postgres import PostgresRepositoryFactory

    return PostgresRepositoryFactory(provider)


def create_local_app(
    settings: Settings | None = None,
    *,
    database_url: str | None = None,
    server_settings: dict[str, str] | None = None,
    min_size: int = 1,
    max_size: int = 10,
    build_factory: FactoryBuilder = postgres_factory,
) -> FastAPI:
    """App backed by an asyncpg pool opened/closed in the FastAPI lifespan."""
    dsn = database_url or os.environ.get(ENV_DATABASE_URL)
    if not dsn:
        raise RuntimeError(f"{ENV_DATABASE_URL} is not set")
    provider = PoolConnectionProvider(
        dsn, min_size=min_size, max_size=max_size, server_settings=server_settings
    )
    app = create_app(
        settings=settings, repository_factory=build_factory(provider), lifespan=provider.lifespan
    )
    app.state.connection_provider = provider
    return app


def create_vercel_app(
    settings: Settings | None = None,
    *,
    database_url: str | None = None,
    build_factory: FactoryBuilder = postgres_factory,
) -> FastAPI:
    """App for Vercel Functions: no lifespan, one verified-TLS connection per request.

    Without ``PONKI_DATABASE_URL`` or the other secrets the app still boots and only
    ``/health`` works, so a preview deployment without secrets fails closed.
    """
    dsn = database_url or os.environ.get(ENV_DATABASE_URL)
    factory = build_factory(DirectConnectionProvider(dsn)) if dsn else None
    return create_app(settings=settings, repository_factory=factory)


def hyperdrive_factory_for(
    build_factory: FactoryBuilder = postgres_factory,
) -> Callable[[Request], RepositoryFactory | None]:
    """Per-request resolver: the Workers ``env`` only exists inside a request."""

    def resolve(request: Request) -> RepositoryFactory | None:
        env = request.scope.get("env")
        binding = getattr(env, HYPERDRIVE_BINDING, None) if env is not None else None
        if binding is None:
            return None  # -> 503 SERVICE_UNAVAILABLE
        return build_factory(HyperdriveConnectionProvider(binding))

    return resolve


def create_workers_app(
    settings: Settings | None = None, *, build_factory: FactoryBuilder = postgres_factory
) -> FastAPI:
    """App for Cloudflare Workers: no lifespan pool, one Hyperdrive connection per request.

    Settings are read lazily from the Workers ``env`` (secrets) on the first request.
    """
    return create_app(
        settings=settings, request_repository_factory=hyperdrive_factory_for(build_factory)
    )
