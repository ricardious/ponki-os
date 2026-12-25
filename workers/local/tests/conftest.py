"""In-memory fake of the PonkiOS API served through ``httpx.MockTransport``.

It implements the routes of ``ponki_contracts.routes`` with the semantics of ADR-0005 /
ADR-0006 (auth matrix, leases, LEASE_LOST reasons, idempotent completion replay, retries)
so the worker can be developed and tested without the backend, network or PostgreSQL.
Fault injection (`fail_next`) simulates 5xx/429 responses and connection errors.
"""

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from ponki_contracts import routes
from ponki_contracts.errors import ErrorCode, ErrorDetail, error_response
from ponki_contracts.jobs import (
    JOB_HANDLERS,
    JobCreateRequest,
    JobType,
    result_digest,
    validate_result,
)
from ponki_contracts.workers import WorkerRegisterRequest
from ponki_worker.credentials import WorkerCredentials
from ponki_worker.settings import WorkerConfig

ADMIN_TOKEN = "pka_" + "A" * 43
WORKER_TOKEN = "pkw_" + "B" * 43
API_URL = "https://api.ponki.test"

_STATUS_CODES = {
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.RATE_LIMITED,
    500: ErrorCode.INTERNAL_ERROR,
    503: ErrorCode.SERVICE_UNAVAILABLE,
}


def now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@dataclass
class FakeJob:
    id: UUID
    type: str
    payload: dict[str, Any]
    max_attempts: int = 3
    priority: int = 50
    status: str = "QUEUED"
    attempts: int = 0
    lease_token: UUID | None = None
    lease_expires_at: datetime | None = None
    assigned_worker_id: UUID | None = None
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    deadline_at: datetime | None = None
    idempotency_key: str | None = None
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)
    completed_at: datetime | None = None
    # lease token -> ack, to replay complete/fail idempotently (ADR-0006).
    acks: dict[UUID, dict[str, Any]] = field(default_factory=dict)
    heartbeats: int = 0

    def view(self) -> dict[str, Any]:
        caps = sorted(
            c.value
            for c in (
                JOB_HANDLERS[JobType(self.type)].required_capabilities
                if self.type in JobType
                else []
            )
        )
        return {
            "id": str(self.id),
            "type": self.type,
            "status": self.status,
            "priority": self.priority,
            "payload": self.payload,
            "result": self.result,
            "result_sha256": result_digest(self.result) if self.result else None,
            "error": self.error,
            "required_capabilities": caps,
            "assigned_worker_id": str(self.assigned_worker_id) if self.assigned_worker_id else None,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "idempotency_key": self.idempotency_key,
            "scheduled_at": iso(self.created_at),
            "deadline_at": iso(self.deadline_at),
            "lease_expires_at": iso(self.lease_expires_at),
            "created_at": iso(self.created_at),
            "updated_at": iso(self.updated_at),
            "completed_at": iso(self.completed_at),
        }


@dataclass
class Fault:
    status: int | None = None
    exc: type[Exception] | None = None
    retry_after: float | None = None


@dataclass
class Call:
    route: str
    body: Any
    headers: httpx.Headers
    url: httpx.URL


def _compile(path: str) -> re.Pattern[str]:
    return re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path) + "$")


_ROUTE_PATTERNS = [(r, _compile(r.path)) for r in routes.ROUTES]


class FakeApi:
    def __init__(
        self,
        *,
        lease_seconds: float = 0.6,
        heartbeat_interval: int = 1,
        poll_interval: int = 1,
        retry_after: int = 0,
    ) -> None:
        self.lease_seconds = lease_seconds
        self.heartbeat_interval = heartbeat_interval
        self.poll_interval = poll_interval
        self.retry_after = retry_after
        self.worker_id = uuid4()
        self.worker_name = "test-pc"
        self.worker_capabilities = ["echo"]
        self.worker_enabled = True
        self.worker_token = WORKER_TOKEN
        self.last_heartbeat: datetime | None = None
        self.jobs: dict[UUID, FakeJob] = {}
        self.calls: list[Call] = []
        self.faults: dict[str, list[Fault]] = {}
        self.respect_job_types = True
        self.admin_token = ADMIN_TOKEN
        self.url = API_URL

    # ------------------------------------------------------------ test helpers

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def credentials(self, **overrides: Any) -> WorkerCredentials:
        data: dict[str, Any] = {
            "worker_id": self.worker_id,
            "name": self.worker_name,
            "capabilities": self.worker_capabilities,
            "api_url": API_URL,
            "token": SecretStr(self.worker_token),
            "token_expires_at": now() + timedelta(days=90),
        }
        data.update(overrides)
        return WorkerCredentials(**data)

    def add_job(
        self,
        job_type: str = "echo",
        payload: dict[str, Any] | None = None,
        *,
        max_attempts: int = 3,
        deadline_at: datetime | None = None,
    ) -> UUID:
        job = FakeJob(
            id=uuid4(),
            type=job_type,
            payload=payload if payload is not None else {"message": "hola"},
            max_attempts=max_attempts,
            deadline_at=deadline_at,
        )
        self.jobs[job.id] = job
        return job.id

    def cancel(self, job_id: UUID) -> None:
        job = self.jobs[job_id]
        job.status = "CANCELLED"
        job.lease_token = None
        job.lease_expires_at = None
        job.completed_at = now()

    def supersede(self, job_id: UUID) -> None:
        """Simulate the job being reclaimed by someone else with a new lease."""
        job = self.jobs[job_id]
        job.lease_token = uuid4()
        job.lease_expires_at = now() + timedelta(seconds=60)

    def fail_next(
        self,
        route: str,
        *,
        times: int = 1,
        status: int | None = 503,
        exc: type[Exception] | None = None,
        retry_after: float | None = None,
    ) -> None:
        fault = Fault(status=None if exc else status, exc=exc, retry_after=retry_after)
        self.faults.setdefault(route, []).extend([fault] * times)

    def calls_to(self, route: str) -> list[Call]:
        return [c for c in self.calls if c.route == route]

    # ------------------------------------------------------------ HTTP plumbing

    def _error(
        self,
        code: ErrorCode,
        message: str,
        *,
        reason: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        details = [ErrorDetail(reason=reason)] if reason else None
        status, body = error_response(code, message, request_id="req-fake", details=details)
        return httpx.Response(status, json=body, headers=headers)

    def _ok(self, status: int, body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(status, json=body)

    def _auth(self, request: httpx.Request, access: routes.Access, params: dict[str, str]):
        if access is routes.Access.PUBLIC:
            return None
        header = request.headers.get("Authorization", "")
        token = header.removeprefix("Bearer ") if header.startswith("Bearer ") else ""
        is_admin = token == ADMIN_TOKEN
        is_worker = token == self.worker_token and self.worker_enabled
        if not (is_admin or is_worker):
            return self._error(ErrorCode.UNAUTHENTICATED, "invalid credentials")
        admin_only = access in (routes.Access.ADMIN, routes.Access.ADMIN_ROOT)
        if admin_only and not is_admin:
            return self._error(ErrorCode.FORBIDDEN, "admin only")
        if not admin_only and not is_worker:
            return self._error(ErrorCode.FORBIDDEN, "worker only")
        if access is routes.Access.WORKER_SELF and params.get("worker_id") != str(self.worker_id):
            return self._error(ErrorCode.FORBIDDEN, "not this worker")
        return None

    def handle(self, request: httpx.Request) -> httpx.Response:
        route, params = None, {}
        for candidate, pattern in _ROUTE_PATTERNS:
            m = pattern.match(request.url.path)
            if m and candidate.method == request.method:
                route, params = candidate, m.groupdict()
                break
        if route is None:
            return self._error(ErrorCode.NOT_FOUND, "no such route")
        body = httpx.Response(200, content=request.content).json() if request.content else None
        self.calls.append(Call(route.name, body, request.headers, request.url))

        if queue := self.faults.get(route.name):
            fault = queue.pop(0)
            if fault.exc is not None:
                raise fault.exc("injected failure", request=request)  # type: ignore[call-arg]
            assert fault.status is not None
            headers = {"Retry-After": str(fault.retry_after)} if fault.retry_after else None
            return self._error(_STATUS_CODES[fault.status], "injected", headers=headers)

        if (denied := self._auth(request, route.access, params)) is not None:
            return denied
        return getattr(self, f"_route_{route.name}")(request, params, body)

    # ------------------------------------------------------------ routes

    def _route_health(self, *_: Any) -> httpx.Response:
        return self._ok(200, {"status": "ok"})

    def _route_status(self, *_: Any) -> httpx.Response:
        counts: dict[str, int] = {}
        for job in self.jobs.values():
            counts[job.status] = counts.get(job.status, 0) + 1
        return self._ok(
            200,
            {
                "api_version": "v1",
                "contracts_version": "0.1.0",
                "database": "ok",
                "server_time": iso(now()),
                "workers_online": int(self.last_heartbeat is not None),
                "jobs_by_status": counts,
            },
        )

    def _worker_view(self) -> dict[str, Any]:
        online = self.last_heartbeat is not None and now() - self.last_heartbeat < timedelta(
            seconds=120
        )
        return {
            "id": str(self.worker_id),
            "name": self.worker_name,
            "capabilities": self.worker_capabilities,
            "enabled": self.worker_enabled,
            "online": online,
            "last_heartbeat": iso(self.last_heartbeat),
            "created_at": iso(now()),
        }

    def _route_worker_register(self, _req: Any, _p: Any, body: Any) -> httpx.Response:
        try:
            reg = WorkerRegisterRequest.model_validate(body)
        except ValidationError:
            return self._error(ErrorCode.VALIDATION_ERROR, "invalid body")
        self.worker_name = reg.name
        self.worker_capabilities = [c.value for c in reg.capabilities]
        return self._ok(
            201,
            {
                "worker": self._worker_view(),
                "token": self.worker_token,
                "token_expires_at": iso(now() + timedelta(days=reg.token_ttl_days)),
            },
        )

    def _route_worker_list(self, *_: Any) -> httpx.Response:
        return self._ok(200, {"items": [self._worker_view()]})

    def _route_worker_heartbeat(self, *_: Any) -> httpx.Response:
        self.last_heartbeat = now()
        return self._ok(
            200, {"server_time": iso(now()), "poll_interval_seconds": self.poll_interval}
        )

    def _route_job_create(self, _req: Any, _p: Any, body: Any) -> httpx.Response:
        try:
            req = JobCreateRequest.model_validate(body)
        except ValidationError:
            return self._error(ErrorCode.VALIDATION_ERROR, "invalid job")
        for job in self.jobs.values():
            if req.idempotency_key and job.idempotency_key == req.idempotency_key:
                return self._ok(200, job.view())
        job = FakeJob(
            id=uuid4(),
            type=req.type.value,
            payload=req.payload,
            max_attempts=req.max_attempts,
            priority=req.priority,
            idempotency_key=req.idempotency_key,
        )
        self.jobs[job.id] = job
        return self._ok(201, job.view())

    def _route_job_list(self, request: httpx.Request, *_: Any) -> httpx.Response:
        status = request.url.params.get("status")
        items = [j.view() for j in self.jobs.values() if status is None or j.status == status]
        limit = int(request.url.params.get("limit", 50))
        return self._ok(200, {"items": items[:limit], "next_cursor": None})

    def _route_job_get(self, _req: Any, params: dict[str, str], _b: Any) -> httpx.Response:
        job = self.jobs.get(UUID(params["job_id"]))
        if job is None:
            return self._error(ErrorCode.NOT_FOUND, "job not found")
        return self._ok(200, job.view())

    def _route_job_cancel(self, _req: Any, params: dict[str, str], _b: Any) -> httpx.Response:
        self.cancel(UUID(params["job_id"]))
        return self._ok(200, self.jobs[UUID(params["job_id"])].view())

    def _route_job_artifacts(self, _req: Any, params: dict[str, str], _b: Any) -> httpx.Response:
        job = self.jobs[UUID(params["job_id"])]
        items = [
            {"id": str(uuid4()), "job_id": str(job.id), "created_at": iso(now()), **a}
            for a in (job.result or {}).get("artifacts", [])
        ]
        return self._ok(200, {"items": items})

    def _decide(self, params: dict[str, str], body: Any, status: str) -> httpx.Response:
        job = self.jobs[UUID(params["job_id"])]
        if job.result is None or body["subject_sha256"] != result_digest(job.result):
            return self._error(ErrorCode.CONFLICT, "result version does not match")
        job.status = status
        return self._ok(200, job.view())

    def _route_job_approve(self, _req: Any, params: dict[str, str], body: Any) -> httpx.Response:
        return self._decide(params, body, "COMPLETED")

    def _route_job_reject(self, _req: Any, params: dict[str, str], body: Any) -> httpx.Response:
        return self._decide(params, body, "REJECTED")

    def _recover_expired(self) -> None:
        for job in self.jobs.values():
            if job.status == "RUNNING" and job.lease_expires_at and job.lease_expires_at <= now():
                job.status = "QUEUED" if job.attempts < job.max_attempts else "FAILED"
                job.lease_token = None
                job.lease_expires_at = None

    def _route_job_claim(self, _req: Any, _p: Any, body: Any) -> httpx.Response:
        self._recover_expired()
        wanted = set((body or {}).get("job_types") or [])
        for job in self.jobs.values():
            if job.status != "QUEUED":
                continue
            if self.respect_job_types and wanted and job.type not in wanted:
                continue
            job.status = "RUNNING"
            job.attempts += 1
            job.lease_token = uuid4()
            job.lease_expires_at = now() + timedelta(seconds=self.lease_seconds)
            job.assigned_worker_id = self.worker_id
            return self._ok(
                200,
                {
                    "job": {
                        "id": str(job.id),
                        "type": job.type,
                        "payload": job.payload,
                        "attempt": job.attempts,
                        "max_attempts": job.max_attempts,
                        "deadline_at": iso(job.deadline_at),
                        "lease": {
                            "token": str(job.lease_token),
                            "expires_at": iso(job.lease_expires_at),
                            "heartbeat_interval_seconds": self.heartbeat_interval,
                        },
                    },
                    "retry_after_seconds": self.retry_after,
                    "server_time": iso(now()),
                },
            )
        return self._ok(
            200, {"job": None, "retry_after_seconds": self.retry_after, "server_time": iso(now())}
        )

    def _lease_check(self, params: dict[str, str], body: Any) -> tuple[FakeJob | None, Any]:
        job = self.jobs.get(UUID(params["job_id"]))
        if job is None:
            return None, self._error(ErrorCode.NOT_FOUND, "job not found")
        token = UUID(body["lease_token"])
        if token in job.acks:
            return job, ("replay", job.acks[token])
        if job.status == "CANCELLED":
            return job, self._error(ErrorCode.LEASE_LOST, "job cancelled", reason="cancelled")
        if job.status in ("COMPLETED", "FAILED"):
            return job, self._error(ErrorCode.LEASE_LOST, "job finished", reason="finished")
        if job.lease_token != token:
            return job, self._error(ErrorCode.LEASE_LOST, "lease superseded", reason="superseded")
        if job.lease_expires_at is None or job.lease_expires_at <= now():
            return job, self._error(ErrorCode.LEASE_LOST, "lease expired", reason="expired")
        return job, None

    def _route_job_heartbeat(self, _req: Any, params: dict[str, str], body: Any):
        job, problem = self._lease_check(params, body)
        if problem is not None:
            if isinstance(problem, tuple):
                return self._error(ErrorCode.LEASE_LOST, "job finished", reason="finished")
            return problem
        assert job is not None
        job.heartbeats += 1
        job.lease_expires_at = now() + timedelta(seconds=self.lease_seconds)
        return self._ok(
            200, {"lease_expires_at": iso(job.lease_expires_at), "server_time": iso(now())}
        )

    def _finish(self, job: FakeJob, token: UUID, ack: dict[str, Any]) -> httpx.Response:
        job.acks[token] = ack
        job.lease_token = None
        job.lease_expires_at = None
        job.updated_at = now()
        return self._ok(200, ack)

    def _route_job_complete(self, _req: Any, params: dict[str, str], body: Any):
        job, problem = self._lease_check(params, body)
        if isinstance(problem, tuple):
            return self._ok(200, problem[1])
        if problem is not None:
            return problem
        assert job is not None
        try:
            job.result = validate_result(JobType(job.type), body["result"])
        except (ValidationError, ValueError):
            return self._error(ErrorCode.VALIDATION_ERROR, "invalid result")
        job.status = "COMPLETED"
        job.completed_at = now()
        ack = {"id": str(job.id), "status": "COMPLETED", "attempts": job.attempts}
        return self._finish(job, UUID(body["lease_token"]), ack)

    def _route_job_fail(self, _req: Any, params: dict[str, str], body: Any):
        job, problem = self._lease_check(params, body)
        if isinstance(problem, tuple):
            return self._ok(200, problem[1])
        if problem is not None:
            return problem
        assert job is not None
        job.error = body["error"]
        retry = body["error"]["retryable"] and job.attempts < job.max_attempts
        job.status = "QUEUED" if retry else "FAILED"
        if not retry:
            job.completed_at = now()
        ack = {
            "id": str(job.id),
            "status": job.status,
            "attempts": job.attempts,
            "next_attempt_at": iso(now()) if retry else None,
        }
        return self._finish(job, UUID(body["lease_token"]), ack)


# ---------------------------------------------------------------- fixtures


@pytest.fixture
def api() -> FakeApi:
    return FakeApi()


@pytest.fixture
def fast_config() -> WorkerConfig:
    return WorkerConfig(
        poll_min_seconds=0.01,
        poll_max_seconds=0.05,
        poll_jitter=0.0,
        backoff_base_seconds=0.01,
        backoff_max_seconds=0.05,
        worker_heartbeat_seconds=0.05,
        job_timeout_seconds=2.0,
        shutdown_grace_seconds=0.5,
        request_timeout_seconds=1.0,
    )


@pytest.fixture(autouse=True)
def _reset_worker_logging() -> Iterator[None]:
    """``configure_logging`` (used by ``worker start``) installs handlers bound to the
    test's stderr; reset them so later tests (and caplog) are unaffected."""
    yield
    root = logging.getLogger("ponki_worker")
    root.handlers.clear()
    root.propagate = True
    root.setLevel(logging.NOTSET)
