"""Execution of a single leased job.

Responsibilities:

* resolve the handler from the explicit registry (unknown types are rejected, not run);
* validate payload and result against the shared contract models;
* renew the lease periodically while the handler runs (job heartbeat);
* stop the handler cooperatively on cancellation / lease loss / timeout / shutdown;
* report ``complete`` or ``fail`` with retries, relying on the API's idempotent replay.

Lease time is tracked with the local monotonic clock using the *server's* ``expires_at -
server_time`` delta, so wall-clock skew between PC and API does not matter.
"""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from ponki_contracts.jobs import (
    JOB_HANDLERS,
    ClaimedJob,
    JobAck,
    JobCompleteRequest,
    JobErrorInfo,
    JobFailRequest,
    JobHeartbeatRequest,
)
from ponki_contracts.lifecycle import JobStatus
from ponki_worker.backoff import ExponentialBackoff, Uniform
from ponki_worker.client import PonkiClient
from ponki_worker.errors import (
    ApiError,
    LeaseLostError,
    PonkiError,
    UnsupportedClaimedJobError,
    is_retryable,
)
from ponki_worker.handlers import (
    HandlerFailedError,
    HandlerRegistry,
    JobCancelledError,
    JobContext,
    LocalHandler,
)
from ponki_worker.logs import log_event
from ponki_worker.settings import WorkerConfig

logger = logging.getLogger("ponki_worker.executor")

# How long a handler gets to honour cancellation before it is abandoned.
HANDLER_STOP_GRACE_SECONDS = 5.0
# Upper bound for the best-effort ``fail`` sent while shutting down.
SHUTDOWN_REPORT_TIMEOUT_SECONDS = 5.0
# Lease TTL assumed when rejecting a job whose claim response could not be fully parsed.
UNPARSED_LEASE_TTL_SECONDS = 30.0


class Outcome(StrEnum):
    COMPLETED = "completed"  # result accepted by the API
    FAILED = "failed"  # failure accepted by the API (it may re-queue the job)
    ABANDONED = "abandoned"  # lease lost/cancelled/expired: nothing (more) reported
    REPORT_FAILED = "report_failed"  # could not deliver the outcome; the lease will expire


@dataclass(frozen=True, slots=True)
class JobOutcome:
    job_id: UUID
    outcome: Outcome
    error_code: str | None = None
    reason: str | None = None
    ack_status: JobStatus | None = None


class LeaseState:
    def __init__(
        self,
        token: UUID,
        ttl_seconds: float,
        interval_seconds: float,
        clock: Callable[[], float],
    ) -> None:
        self.token = token
        self.interval = interval_seconds
        self._clock = clock
        self._deadline = clock() + ttl_seconds
        self.lost_reason: str | None = None

    @property
    def lost(self) -> bool:
        return self.lost_reason is not None

    def remaining(self) -> float:
        return self._deadline - self._clock()

    def renew(self, ttl_seconds: float) -> None:
        self._deadline = self._clock() + ttl_seconds

    def mark_lost(self, reason: str) -> None:
        if self.lost_reason is None:
            self.lost_reason = reason


def _error(code: str, message: str, *, retryable: bool) -> JobErrorInfo:
    return JobErrorInfo(code=code, message=message[:2000], retryable=retryable)


class JobExecutor:
    def __init__(
        self,
        client: PonkiClient,
        registry: HandlerRegistry,
        config: WorkerConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        uniform: Uniform | None = None,
    ) -> None:
        self._client = client
        self._registry = registry
        self._config = config
        self._clock = clock
        self._uniform = uniform

    def _backoff(self) -> ExponentialBackoff:
        return ExponentialBackoff(
            self._config.backoff_base_seconds,
            self._config.backoff_max_seconds,
            uniform=self._uniform,
        )

    # ------------------------------------------------------------ entry points

    async def execute(self, job: ClaimedJob, server_time: datetime) -> JobOutcome:
        lease = LeaseState(
            job.lease.token,
            (job.lease.expires_at - server_time).total_seconds(),
            float(job.lease.heartbeat_interval_seconds),
            self._clock,
        )
        log_event(
            logger,
            logging.INFO,
            "job.started",
            job_id=str(job.id),
            job_type=job.type.value,
            attempt=job.attempt,
            max_attempts=job.max_attempts,
            payload_bytes=len(json.dumps(job.payload, ensure_ascii=False).encode()),
            lease_ttl_s=round(lease.remaining(), 3),
        )

        handler = self._registry.get(job.type.value)
        if handler is None:
            return await self._fail(
                job.id,
                lease,
                _error(
                    "unsupported_job_type",
                    "this worker has no handler for the job type",
                    retryable=False,
                ),
            )
        spec = JOB_HANDLERS[handler.job_type]
        try:
            payload = spec.payload_model.model_validate(job.payload)
        except ValidationError as exc:
            fields = ",".join(".".join(map(str, e["loc"])) for e in exc.errors()) or "payload"
            return await self._fail(
                job.id,
                lease,
                _error("invalid_payload", f"payload failed validation: {fields}", retryable=False),
            )

        timeout = self._timeout_for(handler, payload, job, server_time)
        if timeout <= 0:
            return await self._fail(
                job.id,
                lease,
                _error("deadline_exceeded", "job deadline already passed", retryable=False),
            )
        return await self._run_handler(job, handler, payload, lease, timeout)

    async def reject_unsupported(self, err: UnsupportedClaimedJobError) -> JobOutcome:
        """Report (never execute) a leased job whose type is unknown to the contracts."""
        job_id = UUID(str(err.job_id))
        lease = LeaseState(UUID(str(err.lease_token)), UNPARSED_LEASE_TTL_SECONDS, 1.0, self._clock)
        log_event(
            logger, logging.WARNING, "job.rejected", job_id=str(job_id), job_type=err.job_type
        )
        return await self._fail(
            job_id,
            lease,
            _error("unsupported_job_type", "job type is not allowed", retryable=False),
        )

    # ------------------------------------------------------------ execution

    def _timeout_for(
        self, handler: LocalHandler, payload: Any, job: ClaimedJob, server_time: datetime
    ) -> float:
        if handler.timeout_for is not None:
            limit = handler.timeout_for(payload)
        else:
            limit = min(
                handler.timeout_seconds or self._config.job_timeout_seconds,
                self._config.job_timeout_seconds,
            )
        if job.deadline_at is not None:
            limit = min(limit, (job.deadline_at - server_time).total_seconds())
        return limit

    async def _run_handler(
        self,
        job: ClaimedJob,
        handler: LocalHandler,
        payload: Any,
        lease: LeaseState,
        limit_s: float,
    ) -> JobOutcome:
        spec = JOB_HANDLERS[handler.job_type]
        cancel_event = asyncio.Event()
        ctx = JobContext(job_id=job.id, attempt=job.attempt, cancel_event=cancel_event)
        handler_task = asyncio.create_task(handler.run(payload, ctx), name=f"job-{job.id}")
        keeper = asyncio.create_task(
            self._keep_lease(job.id, lease, handler_task, cancel_event),
            name=f"lease-{job.id}",
        )
        try:
            done, _ = await asyncio.wait({handler_task}, timeout=limit_s)
            if not done:
                await self._stop_handler(handler_task, cancel_event)
                if lease.lost:
                    return self._abandoned(job.id, lease)
                log_event(
                    logger, logging.WARNING, "job.timeout", job_id=str(job.id), timeout_s=limit_s
                )
                return await self._fail(
                    job.id,
                    lease,
                    _error("timeout", f"handler exceeded {limit_s:g}s", retryable=True),
                )
            if lease.lost or handler_task.cancelled():
                lease.mark_lost("cancelled_locally")
                return self._abandoned(job.id, lease)
            exc = handler_task.exception()
            if isinstance(exc, JobCancelledError):
                lease.mark_lost("cancelled_locally")
                return self._abandoned(job.id, lease)
            if isinstance(exc, HandlerFailedError):
                log_event(
                    logger,
                    logging.WARNING,
                    "job.handler_failed",
                    job_id=str(job.id),
                    code=exc.code,
                )
                return await self._fail(
                    job.id, lease, _error(exc.code, exc.message, retryable=exc.retryable)
                )
            if exc is not None:
                log_event(
                    logger,
                    logging.WARNING,
                    "job.handler_error",
                    job_id=str(job.id),
                    exc_type=type(exc).__name__,
                )
                return await self._fail(
                    job.id,
                    lease,
                    _error("handler_error", f"handler raised {type(exc).__name__}", retryable=True),
                )
            try:
                result = spec.result_model.model_validate(
                    handler_task.result().model_dump(mode="json")
                ).model_dump(mode="json")
            except (ValidationError, AttributeError):
                return await self._fail(
                    job.id,
                    lease,
                    _error("invalid_result", "handler result failed validation", retryable=False),
                )
            return await self._complete(job.id, lease, result)
        except asyncio.CancelledError:
            # Worker shutdown: stop the handler and hand the job back promptly so it does
            # not wait for lease expiry. Best effort, bounded in time.
            await self._stop_handler(handler_task, cancel_event)
            if not lease.lost:
                await self._report_shutdown(job.id, lease)
            raise
        finally:
            keeper.cancel()
            await asyncio.gather(keeper, return_exceptions=True)

    async def _stop_handler(self, task: asyncio.Task[Any], cancel_event: asyncio.Event) -> None:
        cancel_event.set()
        if task.done():
            return
        task.cancel()
        _, pending = await asyncio.wait({task}, timeout=HANDLER_STOP_GRACE_SECONDS)
        if pending:
            log_event(logger, logging.ERROR, "job.handler_unresponsive", task=task.get_name())

    async def _keep_lease(
        self,
        job_id: UUID,
        lease: LeaseState,
        handler_task: asyncio.Task[Any],
        cancel_event: asyncio.Event,
    ) -> None:
        backoff = self._backoff()
        failing = False

        def lose(reason: str) -> None:
            lease.mark_lost(reason)
            cancel_event.set()
            handler_task.cancel()
            log_event(logger, logging.WARNING, "job.lease_lost", job_id=str(job_id), reason=reason)

        while True:
            floor = max(lease.remaining() / 3, 0.01)
            if failing:
                delay = min(backoff.next_delay(), max(lease.remaining() / 2, 0.01))
            else:
                delay = min(lease.interval, floor)
            await asyncio.sleep(delay)
            if lease.remaining() <= 0:
                lose("expired_locally")
                return
            try:
                resp = await self._client.job_heartbeat(
                    job_id, JobHeartbeatRequest(lease_token=lease.token)
                )
            except LeaseLostError as exc:
                lose(exc.reason or "lease_lost")
                return
            except PonkiError as exc:
                if is_retryable(exc):
                    failing = True
                    log_event(
                        logger,
                        logging.WARNING,
                        "job.heartbeat_failed",
                        job_id=str(job_id),
                        error=type(exc).__name__,
                        lease_remaining_s=round(lease.remaining(), 3),
                    )
                    continue
                code = exc.code if isinstance(exc, ApiError) else type(exc).__name__
                lose(f"rejected:{code}")
                return
            lease.renew((resp.lease_expires_at - resp.server_time).total_seconds())
            if failing:
                log_event(logger, logging.INFO, "job.heartbeat_recovered", job_id=str(job_id))
            failing = False
            backoff.reset()

    # ------------------------------------------------------------ reporting

    def _abandoned(self, job_id: UUID, lease: LeaseState) -> JobOutcome:
        log_event(
            logger, logging.WARNING, "job.abandoned", job_id=str(job_id), reason=lease.lost_reason
        )
        return JobOutcome(job_id, Outcome.ABANDONED, reason=lease.lost_reason)

    async def _complete(
        self, job_id: UUID, lease: LeaseState, result: dict[str, Any]
    ) -> JobOutcome:
        ack = await self._report(
            job_id,
            lease,
            "complete",
            lambda: self._client.complete_job(
                job_id, JobCompleteRequest(lease_token=lease.token, result=result)
            ),
        )
        if ack is None:
            return self._unreported(job_id, lease)
        return JobOutcome(job_id, Outcome.COMPLETED, ack_status=ack.status)

    async def _fail(self, job_id: UUID, lease: LeaseState, error: JobErrorInfo) -> JobOutcome:
        ack = await self._report(
            job_id,
            lease,
            "fail",
            lambda: self._client.fail_job(
                job_id, JobFailRequest(lease_token=lease.token, error=error)
            ),
        )
        if ack is None:
            outcome = self._unreported(job_id, lease)
            return JobOutcome(job_id, outcome.outcome, error.code, outcome.reason)
        return JobOutcome(job_id, Outcome.FAILED, error.code, ack_status=ack.status)

    def _unreported(self, job_id: UUID, lease: LeaseState) -> JobOutcome:
        if lease.lost:
            return JobOutcome(job_id, Outcome.ABANDONED, reason=lease.lost_reason)
        return JobOutcome(job_id, Outcome.REPORT_FAILED, reason="report_failed")

    async def _report(
        self,
        job_id: UUID,
        lease: LeaseState,
        op: str,
        call: Callable[[], Awaitable[JobAck]],
    ) -> JobAck | None:
        """Deliver complete/fail. Retries transient errors while the lease is believed
        valid; the API returns the same ack when a delivered call is replayed."""
        backoff = self._backoff()
        while True:
            try:
                ack = await call()
            except LeaseLostError as exc:
                lease.mark_lost(exc.reason or "lease_lost")
                log_event(
                    logger,
                    logging.WARNING,
                    "job.report_rejected",
                    job_id=str(job_id),
                    op=op,
                    reason=lease.lost_reason,
                )
                return None
            except PonkiError as exc:
                remaining = lease.remaining()
                if is_retryable(exc) and remaining > 0 and not lease.lost:
                    retry_after = exc.retry_after if isinstance(exc, ApiError) else None
                    delay = min(backoff.next_delay(at_least=retry_after), remaining)
                    log_event(
                        logger,
                        logging.WARNING,
                        "job.report_retry",
                        job_id=str(job_id),
                        op=op,
                        error=type(exc).__name__,
                        retry_in_s=round(delay, 3),
                    )
                    await asyncio.sleep(delay)
                    continue
                log_event(
                    logger,
                    logging.ERROR,
                    "job.report_failed",
                    job_id=str(job_id),
                    op=op,
                    error=exc.code if isinstance(exc, ApiError) else type(exc).__name__,
                )
                return None
            log_event(
                logger,
                logging.INFO,
                f"job.{'completed' if op == 'complete' else 'failed'}",
                job_id=str(job_id),
                status=ack.status.value,
                attempts=ack.attempts,
            )
            return ack

    async def _report_shutdown(self, job_id: UUID, lease: LeaseState) -> None:
        error = _error("worker_shutdown", "worker stopped before finishing", retryable=True)
        try:
            async with asyncio.timeout(SHUTDOWN_REPORT_TIMEOUT_SECONDS):
                await self._client.fail_job(
                    job_id, JobFailRequest(lease_token=lease.token, error=error)
                )
            log_event(logger, logging.INFO, "job.released", job_id=str(job_id))
        except (PonkiError, TimeoutError) as exc:
            log_event(
                logger,
                logging.WARNING,
                "job.release_failed",
                job_id=str(job_id),
                error=type(exc).__name__,
            )
