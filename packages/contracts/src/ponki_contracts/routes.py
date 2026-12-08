"""HTTP route table: single source of truth for paths, methods, roles and models.

The API must register exactly these routes; the worker client builds URLs from them; the
backend test-suite iterates ``ROUTES`` to assert the authorization matrix.
"""

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel

from ponki_contracts import benchmarks, jobs, workers
from ponki_contracts.common import API_PREFIX


class Access(StrEnum):
    PUBLIC = "public"
    ADMIN = "admin"
    WORKER_SELF = "worker_self"  # worker token whose worker_id == {worker_id} path param
    WORKER = "worker"  # any valid, enabled worker token
    LEASE_HOLDER = "lease_holder"  # worker token + matching, unexpired lease_token in body


@dataclass(frozen=True, slots=True)
class Route:
    name: str
    method: str
    path: str
    access: Access
    request: type[BaseModel] | None
    response: type[BaseModel]
    success_status: int = 200


HEALTH = Route("health", "GET", "/health", Access.PUBLIC, None, workers.HealthResponse)
STATUS = Route("status", "GET", f"{API_PREFIX}/status", Access.ADMIN, None, workers.StatusResponse)

WORKER_REGISTER = Route(
    "worker_register",
    "POST",
    f"{API_PREFIX}/workers/register",
    Access.ADMIN,
    workers.WorkerRegisterRequest,
    workers.WorkerRegisterResponse,
    201,
)
WORKER_LIST = Route(
    "worker_list", "GET", f"{API_PREFIX}/workers", Access.ADMIN, None, workers.WorkerListResponse
)
WORKER_HEARTBEAT = Route(
    "worker_heartbeat",
    "POST",
    f"{API_PREFIX}/workers/{{worker_id}}/heartbeat",
    Access.WORKER_SELF,
    workers.WorkerHeartbeatRequest,
    workers.WorkerHeartbeatResponse,
)

JOB_CREATE = Route(
    "job_create",
    "POST",
    f"{API_PREFIX}/jobs",
    Access.ADMIN,
    jobs.JobCreateRequest,
    jobs.JobView,
    201,  # 200 when an idempotent replay returns the existing job
)
JOB_LIST = Route("job_list", "GET", f"{API_PREFIX}/jobs", Access.ADMIN, None, jobs.JobListResponse)
JOB_GET = Route("job_get", "GET", f"{API_PREFIX}/jobs/{{job_id}}", Access.ADMIN, None, jobs.JobView)
JOB_CLAIM = Route(
    "job_claim",
    "POST",
    f"{API_PREFIX}/jobs/claim",
    Access.WORKER,
    jobs.JobClaimRequest,
    jobs.JobClaimResponse,
)
JOB_HEARTBEAT = Route(
    "job_heartbeat",
    "POST",
    f"{API_PREFIX}/jobs/{{job_id}}/heartbeat",
    Access.LEASE_HOLDER,
    jobs.JobHeartbeatRequest,
    jobs.JobHeartbeatResponse,
)
JOB_COMPLETE = Route(
    "job_complete",
    "POST",
    f"{API_PREFIX}/jobs/{{job_id}}/complete",
    Access.LEASE_HOLDER,
    jobs.JobCompleteRequest,
    jobs.JobAck,
)
JOB_FAIL = Route(
    "job_fail",
    "POST",
    f"{API_PREFIX}/jobs/{{job_id}}/fail",
    Access.LEASE_HOLDER,
    jobs.JobFailRequest,
    jobs.JobAck,
)
JOB_CANCEL = Route(
    "job_cancel",
    "POST",
    f"{API_PREFIX}/jobs/{{job_id}}/cancel",
    Access.ADMIN,
    jobs.JobCancelRequest,
    jobs.JobView,
)

JOB_ARTIFACTS = Route(
    "job_artifacts",
    "GET",
    f"{API_PREFIX}/jobs/{{job_id}}/artifacts",
    Access.ADMIN,
    None,
    jobs.ArtifactListResponse,
)
JOB_APPROVE = Route(
    "job_approve",
    "POST",
    f"{API_PREFIX}/jobs/{{job_id}}/approve",
    Access.ADMIN,
    jobs.JobDecisionRequest,
    jobs.JobView,
)
JOB_REJECT = Route(
    "job_reject",
    "POST",
    f"{API_PREFIX}/jobs/{{job_id}}/reject",
    Access.ADMIN,
    jobs.JobDecisionRequest,
    jobs.JobView,
)

# ---------------------------------------------------------------- benchmarks

BENCHMARK_TARGET_CREATE = Route(
    "benchmark_target_create",
    "POST",
    f"{API_PREFIX}/benchmarks/targets",
    Access.ADMIN,
    benchmarks.BenchmarkTargetCreateRequest,
    benchmarks.BenchmarkTargetView,
    201,
)
BENCHMARK_TARGET_LIST = Route(
    "benchmark_target_list",
    "GET",
    f"{API_PREFIX}/benchmarks/targets",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkTargetListResponse,
)
BENCHMARK_TARGET_STATUS = Route(
    "benchmark_target_status",
    "POST",
    f"{API_PREFIX}/benchmarks/targets/{{slug}}/status",
    Access.ADMIN,
    benchmarks.BenchmarkTargetStatusUpdateRequest,
    benchmarks.BenchmarkTargetView,
)
BENCHMARK_TARGET_WORKER_STATUS = Route(
    "benchmark_target_worker_status",
    "POST",
    f"{API_PREFIX}/benchmarks/targets/{{slug}}/worker-status",
    Access.WORKER,
    benchmarks.BenchmarkTargetStatusUpdateRequest,
    benchmarks.BenchmarkTargetView,
)
BENCHMARK_DEFAULTS_GET = Route(
    "benchmark_defaults_get",
    "GET",
    f"{API_PREFIX}/benchmarks/defaults",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkUserDefaults,
)
BENCHMARK_DEFAULTS_PUT = Route(
    "benchmark_defaults_put",
    "PUT",
    f"{API_PREFIX}/benchmarks/defaults",
    Access.ADMIN,
    benchmarks.BenchmarkUserDefaultsUpdateRequest,
    benchmarks.BenchmarkUserDefaults,
)
BENCHMARK_RESOLVE_URL = Route(
    "benchmark_resolve_url",
    "POST",
    f"{API_PREFIX}/benchmarks/resolve-url",
    Access.ADMIN,
    benchmarks.BenchmarkResolveUrlRequest,
    benchmarks.BenchmarkResolveUrlResponse,
)
BENCHMARK_COMPARE = Route(
    "benchmark_compare",
    "GET",
    f"{API_PREFIX}/benchmarks/compare",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkCompareResponse,
)
BENCHMARK_CREATE = Route(
    "benchmark_create",
    "POST",
    f"{API_PREFIX}/benchmarks",
    Access.ADMIN,
    benchmarks.BenchmarkCreateRequest,
    benchmarks.BenchmarkRunView,
    201,
)
BENCHMARK_LIST = Route(
    "benchmark_list",
    "GET",
    f"{API_PREFIX}/benchmarks",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkRunListResponse,
)
BENCHMARK_GET = Route(
    "benchmark_get",
    "GET",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkRunView,
)
BENCHMARK_CANCEL = Route(
    "benchmark_cancel",
    "POST",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/cancel",
    Access.ADMIN,
    benchmarks.BenchmarkCancelRequest,
    benchmarks.BenchmarkRunView,
)
BENCHMARK_RESULTS = Route(
    "benchmark_results",
    "GET",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/results",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkResultsResponse,
)
BENCHMARK_EVENTS = Route(
    "benchmark_events",
    "GET",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/events",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkEventListResponse,
)
BENCHMARK_METRICS = Route(
    "benchmark_metrics",
    "GET",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/metrics",
    Access.ADMIN,
    None,
    benchmarks.BenchmarkMetricsSummary,
)
BENCHMARK_SYNC_GRADES = Route(
    "benchmark_sync_grades",
    "POST",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/sync-grades",
    Access.ADMIN,
    benchmarks.BenchmarkSyncGradesRequest,
    benchmarks.BenchmarkSyncGradesResponse,
    202,
)
BENCHMARK_IMPORT_KEYS = Route(
    "benchmark_import_keys",
    "POST",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/answer-keys",
    Access.ADMIN,
    benchmarks.ManualAnswerKeyImportRequest,
    benchmarks.BenchmarkResultsResponse,
)
BENCHMARK_MANUAL_GRADE = Route(
    "benchmark_manual_grade",
    "POST",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/grade",
    Access.ADMIN,
    benchmarks.ManualGradeUpdateRequest,
    benchmarks.BenchmarkResultsResponse,
)
BENCHMARK_WORKER_SYNC = Route(
    "benchmark_worker_sync",
    "POST",
    f"{API_PREFIX}/benchmarks/{{benchmark_id}}/worker-sync",
    Access.WORKER,
    benchmarks.BenchmarkWorkerSyncRequest,
    benchmarks.BenchmarkWorkerSyncAck,
)

ROUTES: tuple[Route, ...] = (
    HEALTH,
    STATUS,
    WORKER_REGISTER,
    WORKER_LIST,
    WORKER_HEARTBEAT,
    JOB_CREATE,
    JOB_LIST,
    JOB_GET,
    JOB_CLAIM,
    JOB_HEARTBEAT,
    JOB_COMPLETE,
    JOB_FAIL,
    JOB_CANCEL,
    JOB_ARTIFACTS,
    JOB_APPROVE,
    JOB_REJECT,
    BENCHMARK_TARGET_CREATE,
    BENCHMARK_TARGET_LIST,
    BENCHMARK_TARGET_STATUS,
    BENCHMARK_TARGET_WORKER_STATUS,
    BENCHMARK_DEFAULTS_GET,
    BENCHMARK_DEFAULTS_PUT,
    BENCHMARK_RESOLVE_URL,
    BENCHMARK_COMPARE,
    BENCHMARK_CREATE,
    BENCHMARK_LIST,
    BENCHMARK_GET,
    BENCHMARK_CANCEL,
    BENCHMARK_RESULTS,
    BENCHMARK_EVENTS,
    BENCHMARK_METRICS,
    BENCHMARK_SYNC_GRADES,
    BENCHMARK_IMPORT_KEYS,
    BENCHMARK_MANUAL_GRADE,
    BENCHMARK_WORKER_SYNC,
)
