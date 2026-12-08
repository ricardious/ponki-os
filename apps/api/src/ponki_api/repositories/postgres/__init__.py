"""asyncpg implementations of ``ponki_api.repositories.interfaces`` (PostgreSQL workstream).

Runs unchanged in CPython and in Cloudflare Python Workers (Pyodide): depends only on
asyncpg, the standard library and ``ponki_contracts``. No SQLAlchemy at runtime.
"""

from ponki_api.repositories.postgres.benchmarks import PostgresBenchmarkRepository
from ponki_api.repositories.postgres.events import (
    PostgresHealthRepository,
    PostgresJobEventRepository,
)
from ponki_api.repositories.postgres.factory import (
    PostgresRepositories,
    PostgresRepositoryFactory,
)
from ponki_api.repositories.postgres.jobs import InvalidCursorError, PostgresJobRepository
from ponki_api.repositories.postgres.users import PostgresUserRepository
from ponki_api.repositories.postgres.workers import (
    PostgresWorkerRepository,
    PostgresWorkerTokenRepository,
)

__all__ = [
    "InvalidCursorError",
    "PostgresBenchmarkRepository",
    "PostgresHealthRepository",
    "PostgresJobEventRepository",
    "PostgresJobRepository",
    "PostgresRepositories",
    "PostgresRepositoryFactory",
    "PostgresUserRepository",
    "PostgresWorkerRepository",
    "PostgresWorkerTokenRepository",
]
