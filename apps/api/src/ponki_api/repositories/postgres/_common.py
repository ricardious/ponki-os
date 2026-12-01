"""Row mapping, JSON encoding and error translation shared by the asyncpg repositories.

JSON is encoded/decoded explicitly (``$n::jsonb`` parameters, ``json.loads`` on read) instead
of registering a connection type codec: a codec costs an extra introspection round-trip on
every fresh connection, and in Cloudflare Workers each request opens a new connection.
"""

import json
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import asyncpg

from ponki_api.repositories.errors import DatabaseUnavailableError
from ponki_api.repositories.records import (
    JobEventRecord,
    JobRecord,
    UserRecord,
    WorkerRecord,
)
from ponki_contracts.jobs import Capability, JobType
from ponki_contracts.lifecycle import JobEventType, JobStatus

JOB_COLUMNS = """
    id, user_id, type, status, priority, payload, result, error, required_capabilities,
    assigned_worker_id, attempts, max_attempts, idempotency_key, lease_token,
    lease_expires_at, scheduled_at, deadline_at, created_at, updated_at, completed_at
"""

WORKER_COLUMNS = """
    id, user_id, name, capabilities, enabled, last_heartbeat, created_at, updated_at
"""


def dump_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def load_json(value: str | None) -> Any:
    return None if value is None else json.loads(value)


def dump_capabilities(capabilities: Iterable[Capability]) -> str:
    """Canonical JSON array (sorted, unique) so equal sets compare equal in SQL."""
    return dump_json(sorted({Capability(c).value for c in capabilities}))


def load_capabilities(value: str) -> frozenset[Capability]:
    return frozenset(Capability(c) for c in json.loads(value))


def as_uuid(value: Any) -> UUID:
    return value if type(value) is UUID else UUID(bytes=value.bytes)


def opt_uuid(value: Any) -> UUID | None:
    return None if value is None else as_uuid(value)


def job_from_row(row: Mapping[str, Any]) -> JobRecord:
    return JobRecord(
        id=as_uuid(row["id"]),
        user_id=as_uuid(row["user_id"]),
        type=JobType(row["type"]),
        status=JobStatus(row["status"]),
        priority=row["priority"],
        payload=load_json(row["payload"]),
        result=load_json(row["result"]),
        error=load_json(row["error"]),
        required_capabilities=load_capabilities(row["required_capabilities"]),
        assigned_worker_id=opt_uuid(row["assigned_worker_id"]),
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        idempotency_key=row["idempotency_key"],
        lease_token=opt_uuid(row["lease_token"]),
        lease_expires_at=row["lease_expires_at"],
        scheduled_at=row["scheduled_at"],
        deadline_at=row["deadline_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row["completed_at"],
    )


def worker_from_row(row: Mapping[str, Any]) -> WorkerRecord:
    return WorkerRecord(
        id=as_uuid(row["id"]),
        user_id=as_uuid(row["user_id"]),
        name=row["name"],
        capabilities=load_capabilities(row["capabilities"]),
        enabled=row["enabled"],
        last_heartbeat=row["last_heartbeat"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def user_from_row(row: Mapping[str, Any]) -> UserRecord:
    return UserRecord(
        id=as_uuid(row["id"]),
        name=row["name"],
        email=row["email"],
        role=row["role"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def event_from_row(row: Mapping[str, Any]) -> JobEventRecord:
    return JobEventRecord(
        id=as_uuid(row["id"]),
        job_id=as_uuid(row["job_id"]),
        worker_id=opt_uuid(row["worker_id"]),
        event_type=JobEventType(row["event_type"]),
        metadata=load_json(row["metadata"]),
        created_at=row["created_at"],
    )


# Errors that mean "the database cannot be reached / the session is gone", as opposed to
# constraint violations or bugs, which must propagate unchanged.
_UNAVAILABLE: tuple[type[BaseException], ...] = (
    OSError,
    TimeoutError,
    asyncpg.PostgresConnectionError,  # SQLSTATE class 08 (incl. connection does not exist)
    asyncpg.CannotConnectNowError,
    asyncpg.TooManyConnectionsError,
)
# asyncpg.InterfaceError is deliberately NOT mapped: it also signals client-side misuse
# (wrong argument types, concurrent use of one connection), which must surface as a bug.


@asynccontextmanager
async def db_errors() -> AsyncIterator[None]:
    """Translate connectivity failures into :class:`DatabaseUnavailableError`."""
    try:
        yield
    except _UNAVAILABLE as exc:
        raise DatabaseUnavailableError("database unavailable") from exc
