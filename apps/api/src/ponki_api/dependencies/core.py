"""Settings and per-request repository access."""

import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Annotated

from fastapi import Depends, Request
from pydantic import ValidationError

from ponki_api.errors import ApiError, logger
from ponki_api.repositories.errors import DatabaseUnavailableError
from ponki_api.repositories.interfaces import Repositories, RepositoryFactory
from ponki_api.settings import Settings
from ponki_contracts.errors import ErrorCode


def get_settings(request: Request) -> Settings:
    """Settings passed to ``create_app`` or, lazily, from the Workers ``env`` / os.environ.

    Invalid configuration fails closed with a generic 500 (never names the variable).
    """
    state = request.app.state
    settings: Settings | None = getattr(state, "settings", None)
    if settings is not None:
        return settings
    try:
        workers_env = request.scope.get("env")
        if workers_env is not None:
            settings = Settings.from_workers_env(workers_env)
        else:
            settings = Settings.from_mapping(os.environ)
    except ValidationError:
        logger.error("server misconfigured: invalid or missing PONKI_* settings")
        raise ApiError(ErrorCode.INTERNAL_ERROR, "server misconfigured") from None
    state.settings = settings
    return settings


class RepositoryScope:
    """Opens the repository bundle on first use and closes it when the request ends.

    Lazy so that routes like ``/api/v1/status`` and admin authentication do not need a
    database connection unless they actually query it.
    """

    def __init__(self, factory: RepositoryFactory | None) -> None:
        self._factory = factory
        self._stack = AsyncExitStack()
        self._repos: Repositories | None = None

    async def get(self) -> Repositories:
        if self._repos is None:
            if self._factory is None:
                raise DatabaseUnavailableError("no repository factory configured")
            self._repos = await self._stack.enter_async_context(self._factory())
        return self._repos

    async def aclose(self) -> None:
        await self._stack.aclose()


def resolve_repository_factory(request: Request) -> RepositoryFactory | None:
    state = request.app.state
    factory: RepositoryFactory | None = getattr(state, "repository_factory", None)
    if factory is None:
        per_request = getattr(state, "request_repository_factory", None)
        if per_request is not None:
            factory = per_request(request)
    return factory


async def get_repository_scope(request: Request) -> AsyncIterator[RepositoryScope]:
    scope = RepositoryScope(resolve_repository_factory(request))
    try:
        yield scope
    finally:
        await scope.aclose()


RepoScope = Annotated[RepositoryScope, Depends(get_repository_scope)]


async def get_repositories(scope: RepoScope) -> Repositories:
    return await scope.get()


Repos = Annotated[Repositories, Depends(get_repositories)]
AppSettings = Annotated[Settings, Depends(get_settings)]
