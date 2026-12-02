"""Record -> wire view mapping. The only place records become contract models."""

from datetime import UTC, datetime, timedelta

from pydantic import ValidationError

from ponki_api.repositories.records import ArtifactRecord, JobRecord, WorkerRecord
from ponki_contracts.jobs import ArtifactView, JobErrorInfo, JobView, result_digest
from ponki_contracts.workers import WORKER_ONLINE_WINDOW_SECONDS, WorkerView

ONLINE_WINDOW = timedelta(seconds=WORKER_ONLINE_WINDOW_SECONDS)


def utcnow() -> datetime:
    """Host clock, used only for display fields (server_time, derived ``online``).

    Lease and scheduling decisions use the database clock inside the repositories.
    """
    return datetime.now(UTC)


def is_online(last_heartbeat: datetime | None, now: datetime) -> bool:
    return last_heartbeat is not None and now - last_heartbeat < ONLINE_WINDOW


def worker_view(record: WorkerRecord, *, now: datetime | None = None) -> WorkerView:
    return WorkerView(
        id=record.id,
        name=record.name,
        capabilities=sorted(record.capabilities),
        enabled=record.enabled,
        online=is_online(record.last_heartbeat, now or utcnow()),
        last_heartbeat=record.last_heartbeat,
        created_at=record.created_at,
    )


_UNREADABLE_ERROR = JobErrorInfo(
    code="unreadable_error", message="stored error could not be decoded", retryable=False
)


def job_error(error: dict[str, object] | None) -> JobErrorInfo | None:
    if error is None:
        return None
    try:
        return JobErrorInfo.model_validate(error)
    except ValidationError:
        return _UNREADABLE_ERROR


def artifact_view(record: ArtifactRecord) -> ArtifactView:
    return ArtifactView(
        id=record.id,
        job_id=record.job_id,
        name=record.name,
        media_type=record.media_type,
        size_bytes=record.size_bytes,
        sha256=record.sha256,
        created_at=record.created_at,
    )


def job_view(record: JobRecord) -> JobView:
    """``lease_token`` is deliberately not mapped (JobView has no such field)."""
    return JobView(
        id=record.id,
        type=record.type,
        status=record.status,
        priority=record.priority,
        payload=record.payload,
        result=record.result,
        result_sha256=None if record.result is None else result_digest(record.result),
        error=job_error(record.error),
        required_capabilities=sorted(record.required_capabilities),
        assigned_worker_id=record.assigned_worker_id,
        attempts=record.attempts,
        max_attempts=record.max_attempts,
        idempotency_key=record.idempotency_key,
        scheduled_at=record.scheduled_at,
        deadline_at=record.deadline_at,
        lease_expires_at=record.lease_expires_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        completed_at=record.completed_at,
    )
