"""Bundle of asyncpg repositories bound to one connection, and the request-scoped factory.

The :class:`~ponki_api.repositories.interfaces.ConnectionProvider` implementations (asyncpg
pool in CPython, per-request Hyperdrive connection in Workers) belong to the Backend
workstream; this factory accepts any of them.
"""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager

import asyncpg

from ponki_api.repositories.interfaces import ConnectionProvider
from ponki_api.repositories.postgres._common import db_errors
from ponki_api.repositories.postgres.artifacts import PostgresArtifactRepository
from ponki_api.repositories.postgres.events import (
    PostgresHealthRepository,
    PostgresJobEventRepository,
)
from ponki_api.repositories.postgres.jobs import PostgresJobRepository
from ponki_api.repositories.postgres.quizzes import PostgresQuizRepository
from ponki_api.repositories.postgres.sessions import PostgresSessionRepository
from ponki_api.repositories.postgres.users import PostgresUserRepository
from ponki_api.repositories.postgres.workers import (
    PostgresWorkerRepository,
    PostgresWorkerTokenRepository,
)


class PostgresRepositories:
    """Implements :class:`~ponki_api.repositories.interfaces.Repositories`.

    All repositories share one connection; a connection must never be used by two concurrent
    coroutines (asyncpg forbids it), so one bundle serves one request at a time.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self.users = PostgresUserRepository(conn)
        self.workers = PostgresWorkerRepository(conn)
        self.worker_tokens = PostgresWorkerTokenRepository(conn)
        self.sessions = PostgresSessionRepository(conn)
        self.jobs = PostgresJobRepository(conn)
        self.job_events = PostgresJobEventRepository(conn)
        self.artifacts = PostgresArtifactRepository(conn)
        self.quizzes = PostgresQuizRepository(conn)
        self.health = PostgresHealthRepository(conn)


class PostgresRepositoryFactory:
    """Implements :class:`~ponki_api.repositories.interfaces.RepositoryFactory`."""

    def __init__(self, provider: ConnectionProvider) -> None:
        self._provider = provider

    def __call__(self) -> AbstractAsyncContextManager[PostgresRepositories]:
        return self._open()

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[PostgresRepositories]:
        async with AsyncExitStack() as stack:
            # Only acquisition failures are translated; errors from the caller's body propagate.
            async with db_errors():
                conn = await stack.enter_async_context(self._provider.acquire())
            yield PostgresRepositories(conn)
