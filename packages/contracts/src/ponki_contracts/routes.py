"""HTTP route table: single source of truth for paths, methods, roles and models.

The API must register exactly these routes; the worker client builds URLs from them; the
backend test-suite iterates ``ROUTES`` to assert the authorization matrix.
"""

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel

from ponki_contracts import jobs, workers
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
)
