"""Job creation, queries, cancellation and the worker lease protocol.

Authorization is layered:

* Ownership: every lookup is scoped to the caller's ``user_id``; foreign jobs are 404.
* Lease: ``heartbeat``/``complete``/``fail`` pass ``worker_id`` + ``lease_token`` to the
  repository, which applies them in one conditional ``UPDATE`` and raises ``LEASE_LOST``
  (expired, superseded, cancelled, finished, not_owner). The service never trusts a
  pre-read for that decision.
"""

from typing import Any
from uuid import UUID

from pydantic import ValidationError

from ponki_api.errors import ApiError, validation_details
from ponki_api.repositories.interfaces import Repositories
from ponki_api.repositories.records import FinishOutcome, JobRecord, NewJob, WorkerIdentity
from ponki_api.services import mappers
from ponki_api.services.mappers import artifact_view, job_view
from ponki_contracts.errors import ErrorCode
from ponki_contracts.jobs import (
    JOB_HANDLERS,
    ArtifactListResponse,
    ClaimedJob,
    JobAck,
    JobCancelRequest,
    JobClaimRequest,
    JobClaimResponse,
    JobCompleteRequest,
    JobCreateRequest,
    JobDecisionRequest,
    JobFailRequest,
    JobHeartbeatRequest,
    JobHeartbeatResponse,
    JobListResponse,
    JobType,
    JobView,
    Lease,
    validate_result,
)
from ponki_contracts.lifecycle import (
    DEFAULT_LEASE_POLICY,
    DEFAULT_RETRY_POLICY,
    JobStatus,
    LeasePolicy,
    RetryPolicy,
)
from ponki_contracts.workers import DEFAULT_POLL_INTERVAL_SECONDS

LEASE_POLICY: LeasePolicy = DEFAULT_LEASE_POLICY
RETRY_POLICY: RetryPolicy = DEFAULT_RETRY_POLICY
CLAIM_RETRY_AFTER_SECONDS = DEFAULT_POLL_INTERVAL_SECONDS


# ---------------------------------------------------------------- admin


async def create_job(
    repos: Repositories, *, user_id: UUID, request: JobCreateRequest
) -> tuple[JobView, bool]:
    """Returns ``(view, created)``; ``created=False`` is an idempotent replay (HTTP 200)."""
    spec = JOB_HANDLERS[request.type]
    outcome = await repos.jobs.create(
        NewJob(
            user_id=user_id,
            type=request.type,
            payload=request.payload,  # already validated/normalised by the contract
            required_capabilities=spec.required_capabilities,
            priority=request.priority,
            max_attempts=request.max_attempts,
            scheduled_at=request.scheduled_at,
            deadline_at=request.deadline_at,
            idempotency_key=request.idempotency_key,
        )
    )
    return job_view(outcome.job), outcome.created


async def list_jobs(
    repos: Repositories,
    *,
    user_id: UUID,
    status: JobStatus | None,
    limit: int,
    cursor: str | None,
) -> JobListResponse:
    page = await repos.jobs.list(user_id=user_id, status=status, limit=limit, cursor=cursor)
    return JobListResponse(items=[job_view(r) for r in page.items], next_cursor=page.next_cursor)


async def get_job(repos: Repositories, *, user_id: UUID, job_id: UUID) -> JobView:
    return job_view(await _owned_job(repos, user_id=user_id, job_id=job_id))


async def cancel_job(
    repos: Repositories, *, user_id: UUID, job_id: UUID, request: JobCancelRequest | None
) -> JobView:
    reason = request.reason if request is not None else None
    return job_view(await repos.jobs.cancel(job_id, user_id=user_id, reason=reason))


async def decide_job(
    repos: Repositories,
    *,
    user_id: UUID,
    job_id: UUID,
    approved: bool,
    request: JobDecisionRequest,
) -> JobView:
    record = await repos.jobs.decide(
        job_id,
        user_id=user_id,
        approved=approved,
        subject_sha256=request.subject_sha256,
        note=request.note,
    )
    return job_view(record)


async def list_artifacts(
    repos: Repositories, *, user_id: UUID, job_id: UUID
) -> ArtifactListResponse:
    records = await repos.artifacts.list_for_job(job_id, user_id=user_id)
    return ArtifactListResponse(items=[artifact_view(r) for r in records])


# ---------------------------------------------------------------- worker


async def claim_job(
    repos: Repositories, *, identity: WorkerIdentity, request: JobClaimRequest
) -> JobClaimResponse:
    # Opportunistic recovery (ADR-0006) so expired leases become claimable again.
    await repos.jobs.recover_expired(retry=RETRY_POLICY)
    job_types = _claimable_types(identity, request.job_types)
    record = None
    if job_types:
        record = await repos.jobs.claim(worker=identity, job_types=job_types, lease=LEASE_POLICY)
    return JobClaimResponse(
        job=_claimed(record) if record is not None else None,
        retry_after_seconds=0 if record is not None else CLAIM_RETRY_AFTER_SECONDS,
        server_time=mappers.utcnow(),
    )


async def heartbeat_job(
    repos: Repositories, *, identity: WorkerIdentity, job_id: UUID, request: JobHeartbeatRequest
) -> JobHeartbeatResponse:
    await _owned_job(repos, user_id=identity.user_id, job_id=job_id)
    expires_at = await repos.jobs.renew_lease(
        job_id, worker_id=identity.worker_id, lease_token=request.lease_token, lease=LEASE_POLICY
    )
    return JobHeartbeatResponse(lease_expires_at=expires_at, server_time=mappers.utcnow())


async def complete_job(
    repos: Repositories, *, identity: WorkerIdentity, job_id: UUID, request: JobCompleteRequest
) -> JobAck:
    job = await _owned_job(repos, user_id=identity.user_id, job_id=job_id)
    result = _validated_result(job.type, request.result)
    outcome = await repos.jobs.complete(
        job_id, worker_id=identity.worker_id, lease_token=request.lease_token, result=result
    )
    return _ack(outcome)


async def fail_job(
    repos: Repositories, *, identity: WorkerIdentity, job_id: UUID, request: JobFailRequest
) -> JobAck:
    job = await _owned_job(repos, user_id=identity.user_id, job_id=job_id)
    # A handler that is not retryable (irreversible side effects) is never auto-retried,
    # whatever the worker claims.
    retryable = request.error.retryable and JOB_HANDLERS[job.type].retryable
    outcome = await repos.jobs.fail(
        job_id,
        worker_id=identity.worker_id,
        lease_token=request.lease_token,
        error=request.error.model_dump(mode="json"),
        retryable=retryable,
        retry=RETRY_POLICY,
    )
    return _ack(outcome)


# ---------------------------------------------------------------- helpers


async def _owned_job(repos: Repositories, *, user_id: UUID, job_id: UUID) -> JobRecord:
    record = await repos.jobs.get(job_id, user_id=user_id)
    if record is None:
        raise ApiError(ErrorCode.NOT_FOUND, "job not found")
    return record


def _claimable_types(
    identity: WorkerIdentity, requested: list[JobType] | None
) -> frozenset[JobType]:
    """Types the worker may run given its *stored* capabilities, narrowed by the request."""
    allowed = {
        job_type
        for job_type, spec in JOB_HANDLERS.items()
        if spec.required_capabilities <= identity.capabilities
    }
    if requested is not None:
        allowed &= set(requested)
    return frozenset(allowed)


def _validated_result(job_type: JobType, result: dict[str, Any]) -> dict[str, Any]:
    try:
        return validate_result(job_type, result)
    except ValidationError as exc:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            f"invalid result for job type {job_type.value}",
            details=validation_details(exc.errors(), prefix="body.result"),
        ) from None


def _claimed(record: JobRecord) -> ClaimedJob:
    if record.lease_token is None or record.lease_expires_at is None:
        raise ApiError(ErrorCode.INTERNAL_ERROR)  # repository broke its contract
    return ClaimedJob(
        id=record.id,
        type=record.type,
        payload=record.payload,
        attempt=record.attempts,
        max_attempts=record.max_attempts,
        deadline_at=record.deadline_at,
        lease=Lease(
            token=record.lease_token,
            expires_at=record.lease_expires_at,
            heartbeat_interval_seconds=int(LEASE_POLICY.heartbeat_interval.total_seconds()),
        ),
    )


def _ack(outcome: FinishOutcome) -> JobAck:
    return JobAck(
        id=outcome.job.id,
        status=outcome.job.status,
        attempts=outcome.job.attempts,
        next_attempt_at=outcome.next_attempt_at,
    )
