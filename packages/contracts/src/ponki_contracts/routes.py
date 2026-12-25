"""HTTP route table: single source of truth for paths, methods, roles and models.

The API must register exactly these routes; the worker client builds URLs from them; the
backend test-suite iterates ``ROUTES`` to assert the authorization matrix.
"""

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel

from ponki_contracts import jobs, quizzes, sessions, workers
from ponki_contracts.common import API_PREFIX


class Access(StrEnum):
    PUBLIC = "public"
    ADMIN = "admin"  # administrator token or dashboard session
    ADMIN_ROOT = "admin_root"  # administrator token only: may mint or revoke credentials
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

LOGIN_CODE_CREATE = Route(
    "login_code_create",
    "POST",
    f"{API_PREFIX}/auth/login-codes",
    Access.ADMIN_ROOT,
    None,
    sessions.LoginCodeResponse,
    201,
)
SESSION_CREATE = Route(
    "session_create",
    "POST",
    f"{API_PREFIX}/auth/sessions",
    Access.PUBLIC,  # the one-use code in the body is the credential
    sessions.SessionCreateRequest,
    sessions.SessionCreateResponse,
    201,
)
SESSION_LOGOUT = Route(
    "session_logout",
    "POST",
    f"{API_PREFIX}/auth/logout",
    Access.ADMIN,
    None,
    sessions.SessionRevokeResponse,
)
SESSION_REVOKE_ALL = Route(
    "session_revoke_all",
    "POST",
    f"{API_PREFIX}/auth/sessions/revoke-all",
    Access.ADMIN_ROOT,
    None,
    sessions.SessionRevokeResponse,
)

WORKER_REGISTER = Route(
    "worker_register",
    "POST",
    f"{API_PREFIX}/workers/register",
    Access.ADMIN_ROOT,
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

# ---------------------------------------------------------------- quizzes

QUIZ_TARGET_CREATE = Route(
    "quiz_target_create",
    "POST",
    f"{API_PREFIX}/quizzes/targets",
    Access.ADMIN,
    quizzes.QuizTargetCreateRequest,
    quizzes.QuizTargetView,
    201,
)
QUIZ_TARGET_LIST = Route(
    "quiz_target_list",
    "GET",
    f"{API_PREFIX}/quizzes/targets",
    Access.ADMIN,
    None,
    quizzes.QuizTargetListResponse,
)
QUIZ_TARGET_STATUS = Route(
    "quiz_target_status",
    "POST",
    f"{API_PREFIX}/quizzes/targets/{{slug}}/status",
    Access.ADMIN,
    quizzes.QuizTargetStatusUpdateRequest,
    quizzes.QuizTargetView,
)
QUIZ_TARGET_WORKER_STATUS = Route(
    "quiz_target_worker_status",
    "POST",
    f"{API_PREFIX}/quizzes/targets/{{slug}}/worker-status",
    Access.WORKER,
    quizzes.QuizTargetStatusUpdateRequest,
    quizzes.QuizTargetView,
)
QUIZ_DEFAULTS_GET = Route(
    "quiz_defaults_get",
    "GET",
    f"{API_PREFIX}/quizzes/defaults",
    Access.ADMIN,
    None,
    quizzes.QuizUserDefaults,
)
QUIZ_DEFAULTS_PUT = Route(
    "quiz_defaults_put",
    "PUT",
    f"{API_PREFIX}/quizzes/defaults",
    Access.ADMIN,
    quizzes.QuizUserDefaultsUpdateRequest,
    quizzes.QuizUserDefaults,
)
QUIZ_RESOLVE_URL = Route(
    "quiz_resolve_url",
    "POST",
    f"{API_PREFIX}/quizzes/resolve-url",
    Access.ADMIN,
    quizzes.QuizResolveUrlRequest,
    quizzes.QuizResolveUrlResponse,
)
QUIZ_COMPARE = Route(
    "quiz_compare",
    "GET",
    f"{API_PREFIX}/quizzes/compare",
    Access.ADMIN,
    None,
    quizzes.QuizCompareResponse,
)
QUIZ_CREATE = Route(
    "quiz_create",
    "POST",
    f"{API_PREFIX}/quizzes",
    Access.ADMIN,
    quizzes.QuizCreateRequest,
    quizzes.QuizRunView,
    201,
)
QUIZ_LIST = Route(
    "quiz_list",
    "GET",
    f"{API_PREFIX}/quizzes",
    Access.ADMIN,
    None,
    quizzes.QuizRunListResponse,
)
QUIZ_GET = Route(
    "quiz_get",
    "GET",
    f"{API_PREFIX}/quizzes/{{run_id}}",
    Access.ADMIN,
    None,
    quizzes.QuizRunView,
)
QUIZ_CANCEL = Route(
    "quiz_cancel",
    "POST",
    f"{API_PREFIX}/quizzes/{{run_id}}/cancel",
    Access.ADMIN,
    quizzes.QuizCancelRequest,
    quizzes.QuizRunView,
)
QUIZ_RESULTS = Route(
    "quiz_results",
    "GET",
    f"{API_PREFIX}/quizzes/{{run_id}}/results",
    Access.ADMIN,
    None,
    quizzes.QuizResultsResponse,
)
QUIZ_EVENTS = Route(
    "quiz_events",
    "GET",
    f"{API_PREFIX}/quizzes/{{run_id}}/events",
    Access.ADMIN,
    None,
    quizzes.QuizEventListResponse,
)
QUIZ_METRICS = Route(
    "quiz_metrics",
    "GET",
    f"{API_PREFIX}/quizzes/{{run_id}}/metrics",
    Access.ADMIN,
    None,
    quizzes.QuizMetricsSummary,
)
QUIZ_SYNC_GRADES = Route(
    "quiz_sync_grades",
    "POST",
    f"{API_PREFIX}/quizzes/{{run_id}}/sync-grades",
    Access.ADMIN,
    quizzes.QuizSyncGradesRequest,
    quizzes.QuizSyncGradesResponse,
    202,
)
QUIZ_IMPORT_KEYS = Route(
    "quiz_import_keys",
    "POST",
    f"{API_PREFIX}/quizzes/{{run_id}}/answer-keys",
    Access.ADMIN,
    quizzes.ManualAnswerKeyImportRequest,
    quizzes.QuizResultsResponse,
)
QUIZ_MANUAL_GRADE = Route(
    "quiz_manual_grade",
    "POST",
    f"{API_PREFIX}/quizzes/{{run_id}}/grade",
    Access.ADMIN,
    quizzes.ManualGradeUpdateRequest,
    quizzes.QuizResultsResponse,
)
QUIZ_WORKER_SYNC = Route(
    "quiz_worker_sync",
    "POST",
    f"{API_PREFIX}/quizzes/{{run_id}}/worker-sync",
    Access.WORKER,
    quizzes.QuizWorkerSyncRequest,
    quizzes.QuizWorkerSyncAck,
)

ROUTES: tuple[Route, ...] = (
    HEALTH,
    STATUS,
    LOGIN_CODE_CREATE,
    SESSION_CREATE,
    SESSION_LOGOUT,
    SESSION_REVOKE_ALL,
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
    QUIZ_TARGET_CREATE,
    QUIZ_TARGET_LIST,
    QUIZ_TARGET_STATUS,
    QUIZ_TARGET_WORKER_STATUS,
    QUIZ_DEFAULTS_GET,
    QUIZ_DEFAULTS_PUT,
    QUIZ_RESOLVE_URL,
    QUIZ_COMPARE,
    QUIZ_CREATE,
    QUIZ_LIST,
    QUIZ_GET,
    QUIZ_CANCEL,
    QUIZ_RESULTS,
    QUIZ_EVENTS,
    QUIZ_METRICS,
    QUIZ_SYNC_GRADES,
    QUIZ_IMPORT_KEYS,
    QUIZ_MANUAL_GRADE,
    QUIZ_WORKER_SYNC,
)
