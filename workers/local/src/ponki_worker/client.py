"""Typed asynchronous HTTPX client for the PonkiOS API.

URLs, methods and models come exclusively from ``ponki_contracts.routes``; this module
never imports ``ponki_api`` and never talks to PostgreSQL. Redirects are not followed so a
bearer token is never forwarded to another origin.
"""

import uuid
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Self, TypeVar
from uuid import UUID

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from ponki_contracts import routes
from ponki_contracts.auth import AUTH_HEADER, AUTH_SCHEME, REQUEST_ID_HEADER
from ponki_contracts.benchmarks import (
    BenchmarkCancelRequest,
    BenchmarkCompareResponse,
    BenchmarkCreateRequest,
    BenchmarkEventListResponse,
    BenchmarkMetricsSummary,
    BenchmarkMode,
    BenchmarkResolveUrlRequest,
    BenchmarkResolveUrlResponse,
    BenchmarkResultsResponse,
    BenchmarkRunListResponse,
    BenchmarkRunView,
    BenchmarkSyncGradesRequest,
    BenchmarkSyncGradesResponse,
    BenchmarkTargetCreateRequest,
    BenchmarkTargetListResponse,
    BenchmarkTargetStatusUpdateRequest,
    BenchmarkTargetView,
    BenchmarkUserDefaults,
    BenchmarkUserDefaultsUpdateRequest,
    BenchmarkWorkerSyncAck,
    BenchmarkWorkerSyncRequest,
    EvaluationStatus,
    ExecutionStatus,
    ManualAnswerKeyImportRequest,
    ManualGradeUpdateRequest,
)
from ponki_contracts.errors import ErrorCode, ErrorResponse
from ponki_contracts.jobs import (
    ArtifactListResponse,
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
)
from ponki_contracts.lifecycle import JobStatus
from ponki_contracts.workers import (
    HealthResponse,
    StatusResponse,
    WorkerHeartbeatRequest,
    WorkerHeartbeatResponse,
    WorkerListResponse,
    WorkerRegisterRequest,
    WorkerRegisterResponse,
)
from ponki_worker import __version__
from ponki_worker.errors import (
    ApiError,
    ApiUnavailableError,
    LeaseLostError,
    ProtocolError,
    UnsupportedClaimedJobError,
)

M = TypeVar("M", bound=BaseModel)

USER_AGENT = f"ponki-worker/{__version__}"


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None  # HTTP-date form is not used by the API
    return max(seconds, 0.0)


def _api_error(response: httpx.Response) -> ApiError:
    retry_after = _parse_retry_after(response.headers.get("Retry-After"))
    request_id = response.headers.get(REQUEST_ID_HEADER)
    try:
        body = ErrorResponse.model_validate_json(response.content).error
    except ValidationError:
        return ApiError(
            status_code=response.status_code,
            code=ErrorCode.INTERNAL_ERROR if response.is_server_error else "HTTP_ERROR",
            message=f"unexpected HTTP {response.status_code} without error envelope",
            request_id=request_id,
            retry_after=retry_after,
        )
    reason = body.details[0].reason if body.details else None
    cls = LeaseLostError if body.code is ErrorCode.LEASE_LOST else ApiError
    return cls(
        status_code=response.status_code,
        code=body.code,
        message=body.message,
        request_id=body.request_id or request_id,
        reason=reason,
        retry_after=retry_after,
    )


class _LenientLease(BaseModel):
    token: UUID


class _LenientClaimedJob(BaseModel):
    """Just enough of a claimed job to reject it when its type is unknown."""

    id: UUID
    type: str
    lease: _LenientLease


class PonkiClient:
    """One client per credential. Use as an async context manager."""

    def __init__(
        self,
        base_url: str,
        token: SecretStr | None = None,
        *,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(timeout),
            transport=transport,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------ transport

    async def _request(
        self,
        route: routes.Route,
        *,
        path_params: Mapping[str, str | UUID] | None = None,
        body: BaseModel | None = None,
        params: Mapping[str, str | int] | None = None,
    ) -> Any:
        path = route.path.format(**{k: str(v) for k, v in (path_params or {}).items()})
        headers = {REQUEST_ID_HEADER: uuid.uuid4().hex}
        if route.access is not routes.Access.PUBLIC:
            if self._token is None:
                raise ApiError(
                    status_code=401,
                    code=ErrorCode.UNAUTHENTICATED,
                    message="no credential configured for this request",
                )
            headers[AUTH_HEADER] = f"{AUTH_SCHEME} {self._token.get_secret_value()}"
        json_body = body.model_dump(mode="json") if body is not None else None
        try:
            response = await self._http.request(
                route.method, path, json=json_body, params=params, headers=headers
            )
        except httpx.TransportError as exc:
            # str(exc) may echo the URL but never headers; keep only the type for safety.
            raise ApiUnavailableError(f"{route.name}: {type(exc).__name__}") from None
        if response.status_code != route.success_status and not (
            route is routes.JOB_CREATE and response.status_code == 200
        ):
            if response.is_success:
                raise ProtocolError(f"{route.name}: unexpected status {response.status_code}")
            raise _api_error(response)
        try:
            return response.json()
        except ValueError:
            raise ProtocolError(f"{route.name}: response is not JSON") from None

    @staticmethod
    def _parse(model: type[M], data: Any, route: routes.Route) -> M:
        try:
            return model.model_validate(data)
        except ValidationError:
            raise ProtocolError(f"{route.name}: response does not match contract") from None

    async def _call(self, route: routes.Route, model: type[M], **kwargs: Any) -> M:
        return self._parse(model, await self._request(route, **kwargs), route)

    # ------------------------------------------------------------ public / admin

    async def health(self) -> HealthResponse:
        return await self._call(routes.HEALTH, HealthResponse)

    async def status(self) -> StatusResponse:
        return await self._call(routes.STATUS, StatusResponse)

    async def register_worker(self, request: WorkerRegisterRequest) -> WorkerRegisterResponse:
        return await self._call(routes.WORKER_REGISTER, WorkerRegisterResponse, body=request)

    async def list_workers(self) -> WorkerListResponse:
        return await self._call(routes.WORKER_LIST, WorkerListResponse)

    async def create_job(self, request: JobCreateRequest) -> JobView:
        return await self._call(routes.JOB_CREATE, JobView, body=request)

    async def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> JobListResponse:
        params: dict[str, str | int] = {}
        if status is not None:
            params["status"] = status.value
        if limit is not None:
            params["limit"] = limit
        if cursor:
            params["cursor"] = cursor
        return await self._call(routes.JOB_LIST, JobListResponse, params=params)

    async def get_job(self, job_id: UUID) -> JobView:
        return await self._call(routes.JOB_GET, JobView, path_params={"job_id": job_id})

    async def cancel_job(self, job_id: UUID, reason: str | None = None) -> JobView:
        return await self._call(
            routes.JOB_CANCEL,
            JobView,
            path_params={"job_id": job_id},
            body=JobCancelRequest(reason=reason),
        )

    async def list_artifacts(self, job_id: UUID) -> ArtifactListResponse:
        return await self._call(
            routes.JOB_ARTIFACTS, ArtifactListResponse, path_params={"job_id": job_id}
        )

    async def decide_job(
        self, job_id: UUID, request: JobDecisionRequest, *, approve: bool
    ) -> JobView:
        route = routes.JOB_APPROVE if approve else routes.JOB_REJECT
        return await self._call(route, JobView, path_params={"job_id": job_id}, body=request)

    # ------------------------------------------------------------ worker

    async def worker_heartbeat(
        self, worker_id: UUID, request: WorkerHeartbeatRequest
    ) -> WorkerHeartbeatResponse:
        return await self._call(
            routes.WORKER_HEARTBEAT,
            WorkerHeartbeatResponse,
            path_params={"worker_id": worker_id},
            body=request,
        )

    async def claim(self, request: JobClaimRequest) -> JobClaimResponse:
        """Claim a job. Raises :class:`UnsupportedClaimedJobError` if the server leased a
        job whose type is not in the shared contracts, so the caller can reject it."""
        data = await self._request(routes.JOB_CLAIM, body=request)
        try:
            return JobClaimResponse.model_validate(data)
        except ValidationError:
            job = data.get("job") if isinstance(data, dict) else None
            try:
                lenient = _LenientClaimedJob.model_validate(job)
            except ValidationError:
                raise ProtocolError("job_claim: response does not match contract") from None
            if lenient.type in JobType:
                # Known type but malformed response: do not mislabel it; the lease expires
                # and the server re-queues the job.
                raise ProtocolError("job_claim: response does not match contract") from None
            raise UnsupportedClaimedJobError(
                job_id=lenient.id, job_type=lenient.type[:64], lease_token=lenient.lease.token
            ) from None

    async def job_heartbeat(
        self, job_id: UUID, request: JobHeartbeatRequest
    ) -> JobHeartbeatResponse:
        return await self._call(
            routes.JOB_HEARTBEAT,
            JobHeartbeatResponse,
            path_params={"job_id": job_id},
            body=request,
        )

    async def complete_job(self, job_id: UUID, request: JobCompleteRequest) -> JobAck:
        return await self._call(
            routes.JOB_COMPLETE, JobAck, path_params={"job_id": job_id}, body=request
        )

    async def fail_job(self, job_id: UUID, request: JobFailRequest) -> JobAck:
        return await self._call(
            routes.JOB_FAIL, JobAck, path_params={"job_id": job_id}, body=request
        )

    # ------------------------------------------------------------ benchmarks (admin)

    async def register_benchmark_target(
        self, request: BenchmarkTargetCreateRequest
    ) -> BenchmarkTargetView:
        return await self._call(routes.BENCHMARK_TARGET_CREATE, BenchmarkTargetView, body=request)

    async def list_benchmark_targets(self) -> BenchmarkTargetListResponse:
        return await self._call(routes.BENCHMARK_TARGET_LIST, BenchmarkTargetListResponse)

    async def update_benchmark_target_status(
        self, slug: str, request: BenchmarkTargetStatusUpdateRequest
    ) -> BenchmarkTargetView:
        return await self._call(
            routes.BENCHMARK_TARGET_STATUS,
            BenchmarkTargetView,
            path_params={"slug": slug},
            body=request,
        )

    async def worker_update_benchmark_target_status(
        self, slug: str, request: BenchmarkTargetStatusUpdateRequest
    ) -> BenchmarkTargetView:
        return await self._call(
            routes.BENCHMARK_TARGET_WORKER_STATUS,
            BenchmarkTargetView,
            path_params={"slug": slug},
            body=request,
        )

    async def get_benchmark_defaults(self) -> BenchmarkUserDefaults:
        return await self._call(routes.BENCHMARK_DEFAULTS_GET, BenchmarkUserDefaults)

    async def update_benchmark_defaults(
        self, request: BenchmarkUserDefaultsUpdateRequest
    ) -> BenchmarkUserDefaults:
        return await self._call(routes.BENCHMARK_DEFAULTS_PUT, BenchmarkUserDefaults, body=request)

    async def resolve_benchmark_url(self, url: str) -> BenchmarkResolveUrlResponse:
        return await self._call(
            routes.BENCHMARK_RESOLVE_URL,
            BenchmarkResolveUrlResponse,
            body=BenchmarkResolveUrlRequest(url=url),
        )

    async def create_benchmark(self, request: BenchmarkCreateRequest) -> BenchmarkRunView:
        return await self._call(routes.BENCHMARK_CREATE, BenchmarkRunView, body=request)

    async def list_benchmarks(
        self,
        *,
        target: str | None = None,
        quiz_id: str | None = None,
        mode: BenchmarkMode | None = None,
        provider: str | None = None,
        execution_status: ExecutionStatus | None = None,
        evaluation_status: EvaluationStatus | None = None,
        limit: int = 50,
    ) -> BenchmarkRunListResponse:
        params: dict[str, str | int] = {"limit": limit}
        if target:
            params["target"] = target
        if quiz_id:
            params["quiz_id"] = quiz_id
        if mode:
            params["mode"] = mode.value
        if provider:
            params["provider"] = provider
        if execution_status:
            params["execution_status"] = execution_status.value
        if evaluation_status:
            params["evaluation_status"] = evaluation_status.value
        return await self._call(routes.BENCHMARK_LIST, BenchmarkRunListResponse, params=params)

    async def get_benchmark(self, benchmark_id: UUID) -> BenchmarkRunView:
        return await self._call(
            routes.BENCHMARK_GET, BenchmarkRunView, path_params={"benchmark_id": benchmark_id}
        )

    async def cancel_benchmark(
        self, benchmark_id: UUID, reason: str | None = None
    ) -> BenchmarkRunView:
        return await self._call(
            routes.BENCHMARK_CANCEL,
            BenchmarkRunView,
            path_params={"benchmark_id": benchmark_id},
            body=BenchmarkCancelRequest(reason=reason),
        )

    async def get_benchmark_results(self, benchmark_id: UUID) -> BenchmarkResultsResponse:
        return await self._call(
            routes.BENCHMARK_RESULTS,
            BenchmarkResultsResponse,
            path_params={"benchmark_id": benchmark_id},
        )

    async def get_benchmark_events(
        self, benchmark_id: UUID, *, limit: int = 200
    ) -> BenchmarkEventListResponse:
        return await self._call(
            routes.BENCHMARK_EVENTS,
            BenchmarkEventListResponse,
            path_params={"benchmark_id": benchmark_id},
            params={"limit": limit},
        )

    async def get_benchmark_metrics(self, benchmark_id: UUID) -> BenchmarkMetricsSummary:
        return await self._call(
            routes.BENCHMARK_METRICS,
            BenchmarkMetricsSummary,
            path_params={"benchmark_id": benchmark_id},
        )

    async def compare_benchmarks(
        self, *, quiz_id: str | None = None, target: str | None = None, limit: int = 50
    ) -> BenchmarkCompareResponse:
        params: dict[str, str | int] = {"limit": limit}
        if quiz_id:
            params["quiz_id"] = quiz_id
        if target:
            params["target"] = target
        return await self._call(routes.BENCHMARK_COMPARE, BenchmarkCompareResponse, params=params)

    async def sync_benchmark_grades(
        self, benchmark_id: UUID, moodle_attempt_id: str | None = None
    ) -> BenchmarkSyncGradesResponse:
        return await self._call(
            routes.BENCHMARK_SYNC_GRADES,
            BenchmarkSyncGradesResponse,
            path_params={"benchmark_id": benchmark_id},
            body=BenchmarkSyncGradesRequest(moodle_attempt_id=moodle_attempt_id),
        )

    async def import_benchmark_answer_keys(
        self, benchmark_id: UUID, request: ManualAnswerKeyImportRequest
    ) -> BenchmarkResultsResponse:
        return await self._call(
            routes.BENCHMARK_IMPORT_KEYS,
            BenchmarkResultsResponse,
            path_params={"benchmark_id": benchmark_id},
            body=request,
        )

    async def manual_grade_benchmark(
        self, benchmark_id: UUID, request: ManualGradeUpdateRequest
    ) -> BenchmarkResultsResponse:
        return await self._call(
            routes.BENCHMARK_MANUAL_GRADE,
            BenchmarkResultsResponse,
            path_params={"benchmark_id": benchmark_id},
            body=request,
        )

    # ------------------------------------------------------------ benchmarks (worker)

    async def worker_sync_benchmark(
        self, benchmark_id: UUID, request: BenchmarkWorkerSyncRequest | dict[str, Any]
    ) -> BenchmarkWorkerSyncAck:
        model = (
            request
            if isinstance(request, BenchmarkWorkerSyncRequest)
            else BenchmarkWorkerSyncRequest.model_validate(request)
        )
        return await self._call(
            routes.BENCHMARK_WORKER_SYNC,
            BenchmarkWorkerSyncAck,
            path_params={"benchmark_id": benchmark_id},
            body=model,
        )
