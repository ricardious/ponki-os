"""Worker main loop: liveness heartbeat, adaptive claim polling and bounded concurrency.

Two cooperating loops run until :meth:`WorkerRuntime.request_stop` is called (SIGINT /
SIGTERM in the CLI) or a fatal authentication error occurs:

* heartbeat loop: ``POST /workers/{id}/heartbeat`` every ``worker_heartbeat_seconds``;
  adopts the server's ``poll_interval_seconds`` as the idle polling floor.
* claim loop: waits for a free slot (``max_concurrency``), claims narrowed to the job
  types this worker can run, spawns an executor task per job and adapts its pace.

Network failures, 5xx and 429 never stop the worker: both loops back off exponentially
with jitter and resume when the API is reachable again (logged as ``api.disconnected`` /
``api.reconnected``). 401/403 on worker endpoints mean the token was revoked, expired or
disabled: the worker stops instead of hammering the API.
"""

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable, Coroutine
from typing import Any

from ponki_contracts.jobs import JobClaimRequest, JobType
from ponki_contracts.workers import WorkerHeartbeatRequest
from ponki_worker.backoff import AdaptivePoller, ExponentialBackoff, Uniform
from ponki_worker.client import PonkiClient
from ponki_worker.credentials import WorkerCredentials
from ponki_worker.errors import ApiError, PonkiError, UnsupportedClaimedJobError, is_retryable
from ponki_worker.executor import JobExecutor, JobOutcome
from ponki_worker.handlers import HandlerRegistry, default_registry
from ponki_worker.logs import log_event
from ponki_worker.settings import WorkerConfig

logger = logging.getLogger("ponki_worker.runtime")


class FatalWorkerError(PonkiError):
    """The worker cannot continue (credential rejected, nothing it may run...)."""


def _is_fatal(exc: PonkiError) -> bool:
    return isinstance(exc, ApiError) and exc.is_auth_failure


def _retry_after(exc: PonkiError) -> float | None:
    return exc.retry_after if isinstance(exc, ApiError) else None


def _err(exc: BaseException) -> str:
    return str(exc.code) if isinstance(exc, ApiError) else type(exc).__name__


class WorkerRuntime:
    def __init__(
        self,
        client: PonkiClient,
        credentials: WorkerCredentials,
        *,
        registry: HandlerRegistry | None = None,
        config: WorkerConfig | None = None,
        clock: Callable[[], float] = time.monotonic,
        uniform: Uniform | None = None,
    ) -> None:
        self._client = client
        self._creds = credentials
        self._registry = registry or default_registry()
        self._config = config or WorkerConfig()
        self._executor = JobExecutor(
            client, self._registry, self._config, clock=clock, uniform=uniform
        )
        self._stop = asyncio.Event()
        self._slots = asyncio.Semaphore(self._config.max_concurrency)
        self._tasks: set[asyncio.Task[None]] = set()
        self._poller = AdaptivePoller(
            self._config.poll_min_seconds,
            self._config.poll_max_seconds,
            jitter=self._config.poll_jitter,
            uniform=uniform,
        )
        self._claim_backoff = self._new_backoff(uniform)
        self._heartbeat_backoff = self._new_backoff(uniform)
        self._job_types: list[JobType] = []
        self._disconnected = False
        self.fatal_error: FatalWorkerError | None = None
        self.claimed = 0
        self.outcomes: Counter[str] = Counter()
        self.last_outcomes: list[JobOutcome] = []

    def _new_backoff(self, uniform: Uniform | None) -> ExponentialBackoff:
        return ExponentialBackoff(
            self._config.backoff_base_seconds, self._config.backoff_max_seconds, uniform=uniform
        )

    # ------------------------------------------------------------ control

    @property
    def running_jobs(self) -> int:
        return len(self._tasks)

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def request_stop(self) -> None:
        if not self._stop.is_set():
            log_event(logger, logging.INFO, "worker.stop_requested", running_jobs=self.running_jobs)
            self._stop.set()

    async def run(self, *, max_jobs: int | None = None) -> None:
        """Run until stopped. ``max_jobs`` stops after that many claims have finished."""
        if self._creds.is_expired():
            raise FatalWorkerError("worker token expired; register the worker again")
        self._job_types = self._registry.runnable_types(self._creds.capabilities)
        if not self._job_types:
            raise FatalWorkerError("no local handler matches the capabilities granted")
        log_event(
            logger,
            logging.INFO,
            "worker.starting",
            worker_id=str(self._creds.worker_id),
            name=self._creds.name,
            granted_capabilities=[c.value for c in self._creds.capabilities],
            local_capabilities=[c.value for c in self._registry.capabilities()],
            job_types=[t.value for t in self._job_types],
            max_concurrency=self._config.max_concurrency,
        )
        try:
            await self._authenticate()
            if not self._stop.is_set():
                async with asyncio.TaskGroup() as tg:
                    tg.create_task(self._heartbeat_loop(), name="worker-heartbeat")
                    tg.create_task(self._claim_loop(max_jobs), name="claim-loop")
        finally:
            await self._drain()
            log_event(
                logger,
                logging.INFO,
                "worker.stopped",
                claimed=self.claimed,
                outcomes=dict(self.outcomes),
            )
        if self.fatal_error is not None:
            raise self.fatal_error

    def _fatal(self, exc: PonkiError, where: str) -> None:
        self.fatal_error = FatalWorkerError(
            f"{where}: credential rejected by the API ({_err(exc)}); "
            "the token may be revoked, expired or the worker disabled"
        )
        log_event(logger, logging.ERROR, "worker.fatal", where=where, error=_err(exc))
        self._stop.set()

    async def _sleep(self, delay: float) -> bool:
        """Sleep up to ``delay``; return True if a stop was requested meanwhile."""
        if self._stop.is_set():
            return True
        if delay <= 0:
            return False
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=delay)
        except TimeoutError:
            return False
        return True

    def _mark_disconnected(self, exc: PonkiError, where: str) -> None:
        if not self._disconnected:
            self._disconnected = True
            log_event(logger, logging.WARNING, "api.disconnected", where=where, error=_err(exc))

    def _mark_connected(self) -> None:
        if self._disconnected:
            self._disconnected = False
            log_event(logger, logging.INFO, "api.reconnected")

    # ------------------------------------------------------------ heartbeat

    async def _send_heartbeat(self) -> None:
        resp = await self._client.worker_heartbeat(
            self._creds.worker_id,
            WorkerHeartbeatRequest(
                agent_version=self._config.agent_version, running_jobs=self.running_jobs
            ),
        )
        self._poller.set_server_poll_interval(resp.poll_interval_seconds)
        self._heartbeat_backoff.reset()
        self._mark_connected()

    async def _authenticate(self) -> None:
        """First heartbeat proves the token works; transient errors are retried."""
        while not self._stop.is_set():
            try:
                await self._send_heartbeat()
            except PonkiError as exc:
                if _is_fatal(exc):
                    self._fatal(exc, "authenticate")
                    return
                self._mark_disconnected(exc, "authenticate")
                delay = self._heartbeat_backoff.next_delay(at_least=_retry_after(exc))
                if await self._sleep(delay):
                    return
                continue
            log_event(
                logger,
                logging.INFO,
                "worker.authenticated",
                worker_id=str(self._creds.worker_id),
                poll_floor_s=self._poller.server_poll_interval,
            )
            return

    async def _heartbeat_loop(self) -> None:
        delay = self._config.worker_heartbeat_seconds
        while not await self._sleep(delay):
            try:
                await self._send_heartbeat()
                delay = self._config.worker_heartbeat_seconds
            except PonkiError as exc:
                if _is_fatal(exc):
                    self._fatal(exc, "heartbeat")
                    return
                if is_retryable(exc):
                    self._mark_disconnected(exc, "heartbeat")
                else:
                    log_event(logger, logging.ERROR, "worker.heartbeat_rejected", error=_err(exc))
                delay = min(
                    self._heartbeat_backoff.next_delay(at_least=_retry_after(exc)),
                    self._config.worker_heartbeat_seconds,
                )

    # ------------------------------------------------------------ claim

    async def _acquire_slot(self) -> bool:
        if not self._slots.locked():
            await self._slots.acquire()
            return True
        acquire = asyncio.ensure_future(self._slots.acquire())
        stop = asyncio.ensure_future(self._stop.wait())
        await asyncio.wait({acquire, stop}, return_when=asyncio.FIRST_COMPLETED)
        stop.cancel()
        if not acquire.done():
            acquire.cancel()
        await asyncio.gather(acquire, stop, return_exceptions=True)
        got = acquire.done() and not acquire.cancelled() and acquire.exception() is None
        if got and self._stop.is_set():
            self._slots.release()
            return False
        return got

    def _spawn(self, coro: Coroutine[Any, Any, JobOutcome]) -> None:
        task = asyncio.create_task(self._run_job(coro))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_job(self, coro: Coroutine[Any, Any, JobOutcome]) -> None:
        try:
            outcome = await coro
            self.outcomes[outcome.outcome.value] += 1
            self.last_outcomes = [*self.last_outcomes[-49:], outcome]
        except asyncio.CancelledError:
            self.outcomes["cancelled_on_shutdown"] += 1
            raise
        except Exception as exc:
            # Never let one job take the worker down; details stay out of the logs.
            self.outcomes["crashed"] += 1
            log_event(logger, logging.ERROR, "job.crashed", exc_type=type(exc).__name__)
        finally:
            self._slots.release()

    async def _claim_loop(self, max_jobs: int | None) -> None:
        delay = 0.0
        request = JobClaimRequest(job_types=self._job_types)
        while not await self._sleep(delay):
            if max_jobs is not None and self.claimed >= max_jobs:
                break
            if not await self._acquire_slot():
                break
            try:
                resp = await self._client.claim(request)
            except UnsupportedClaimedJobError as exc:
                self._mark_connected()
                self.claimed += 1
                self._spawn(self._executor.reject_unsupported(exc))
                delay = 0.0
                continue
            except PonkiError as exc:
                self._slots.release()
                if _is_fatal(exc):
                    self._fatal(exc, "claim")
                    return
                if is_retryable(exc):
                    self._mark_disconnected(exc, "claim")
                else:
                    log_event(logger, logging.ERROR, "claim.rejected", error=_err(exc))
                delay = self._claim_backoff.next_delay(at_least=_retry_after(exc))
                log_event(logger, logging.DEBUG, "claim.backoff", delay_s=round(delay, 3))
                continue
            self._mark_connected()
            self._claim_backoff.reset()
            if resp.job is None:
                self._slots.release()
                delay = self._poller.on_empty(float(resp.retry_after_seconds))
                log_event(logger, logging.DEBUG, "claim.empty", next_poll_s=round(delay, 3))
                continue
            self.claimed += 1
            log_event(
                logger,
                logging.INFO,
                "job.claimed",
                job_id=str(resp.job.id),
                job_type=resp.job.type.value,
                attempt=resp.job.attempt,
            )
            self._spawn(self._executor.execute(resp.job, resp.server_time))
            delay = self._poller.on_job()

        if max_jobs is not None and not self._stop.is_set():
            # Finite run: let in-flight jobs finish, then stop the heartbeat loop.
            if self._tasks:
                await asyncio.wait(set(self._tasks))
            self._stop.set()

    async def _drain(self) -> None:
        self._stop.set()
        if not self._tasks:
            return
        pending_tasks = set(self._tasks)
        log_event(logger, logging.INFO, "worker.draining", running_jobs=len(pending_tasks))
        _, pending = await asyncio.wait(pending_tasks, timeout=self._config.shutdown_grace_seconds)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
