"""FastAPI routes for Moodle AI Benchmark Engine (ADR-0027)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query

from ponki_api.dependencies.auth import Admin, Worker
from ponki_api.dependencies.core import Repos
from ponki_api.routes._docs import AUTHED, errors
from ponki_api.services import benchmarks as service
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
from ponki_contracts.routes import (
    BENCHMARK_CANCEL,
    BENCHMARK_COMPARE,
    BENCHMARK_CREATE,
    BENCHMARK_DEFAULTS_GET,
    BENCHMARK_DEFAULTS_PUT,
    BENCHMARK_EVENTS,
    BENCHMARK_GET,
    BENCHMARK_IMPORT_KEYS,
    BENCHMARK_LIST,
    BENCHMARK_MANUAL_GRADE,
    BENCHMARK_METRICS,
    BENCHMARK_RESOLVE_URL,
    BENCHMARK_RESULTS,
    BENCHMARK_SYNC_GRADES,
    BENCHMARK_TARGET_CREATE,
    BENCHMARK_TARGET_LIST,
    BENCHMARK_TARGET_STATUS,
    BENCHMARK_TARGET_WORKER_STATUS,
    BENCHMARK_WORKER_SYNC,
)

router = APIRouter(tags=["benchmarks"])


@router.post(
    BENCHMARK_TARGET_CREATE.path,
    response_model=BenchmarkTargetView,
    status_code=BENCHMARK_TARGET_CREATE.success_status,
    summary="Register or update an authorized Moodle lab target (admin)",
    responses=errors(*AUTHED, 413),
)
async def create_benchmark_target(
    body: BenchmarkTargetCreateRequest, admin: Admin, repos: Repos
) -> BenchmarkTargetView:
    return await service.register_target(repos, user_id=admin.user_id, request=body)


@router.get(
    BENCHMARK_TARGET_LIST.path,
    response_model=BenchmarkTargetListResponse,
    summary="List registered authorized Moodle lab targets (admin)",
    responses=errors(*AUTHED),
)
async def list_benchmark_targets(admin: Admin, repos: Repos) -> BenchmarkTargetListResponse:
    return await service.list_targets(repos, user_id=admin.user_id)


@router.post(
    BENCHMARK_TARGET_STATUS.path,
    response_model=BenchmarkTargetView,
    summary="Update Moodle connection status (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def update_benchmark_target_status(
    slug: str, body: BenchmarkTargetStatusUpdateRequest, admin: Admin, repos: Repos
) -> BenchmarkTargetView:
    return await service.update_target_status(repos, user_id=admin.user_id, slug=slug, request=body)


@router.post(
    BENCHMARK_TARGET_WORKER_STATUS.path,
    response_model=BenchmarkTargetView,
    summary="Report Moodle connection status from local worker (worker)",
    responses=errors(*AUTHED, 404, 413),
)
async def worker_update_benchmark_target_status(
    slug: str, body: BenchmarkTargetStatusUpdateRequest, worker: Worker, repos: Repos
) -> BenchmarkTargetView:
    return await service.update_target_status(
        repos, user_id=worker.identity.user_id, slug=slug, request=body
    )


@router.get(
    BENCHMARK_DEFAULTS_GET.path,
    response_model=BenchmarkUserDefaults,
    summary="Get per-user default benchmark configuration (admin)",
    responses=errors(*AUTHED),
)
async def get_benchmark_defaults(admin: Admin, repos: Repos) -> BenchmarkUserDefaults:
    return await service.get_user_defaults(repos, user_id=admin.user_id)


@router.put(
    BENCHMARK_DEFAULTS_PUT.path,
    response_model=BenchmarkUserDefaults,
    summary="Save per-user default benchmark configuration (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def update_benchmark_defaults(
    body: BenchmarkUserDefaultsUpdateRequest, admin: Admin, repos: Repos
) -> BenchmarkUserDefaults:
    return await service.update_user_defaults(repos, user_id=admin.user_id, request=body)


@router.post(
    BENCHMARK_RESOLVE_URL.path,
    response_model=BenchmarkResolveUrlResponse,
    summary="Parse and validate a Moodle quiz URL against registered targets (admin)",
    responses=errors(*AUTHED, 413),
)
async def resolve_benchmark_url(
    body: BenchmarkResolveUrlRequest, admin: Admin, repos: Repos
) -> BenchmarkResolveUrlResponse:
    return await service.resolve_moodle_url(repos, user_id=admin.user_id, request=body)


@router.get(
    BENCHMARK_COMPARE.path,
    response_model=BenchmarkCompareResponse,
    summary="Compare benchmark runs across models, providers and modes (admin)",
    responses=errors(*AUTHED),
)
async def compare_benchmarks(
    admin: Admin,
    repos: Repos,
    quiz_id: str | None = None,
    target: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> BenchmarkCompareResponse:
    return await service.compare_benchmarks(
        repos, user_id=admin.user_id, quiz_id=quiz_id, target_slug=target, limit=limit
    )


@router.post(
    BENCHMARK_CREATE.path,
    response_model=BenchmarkRunView,
    status_code=BENCHMARK_CREATE.success_status,
    summary="Create a benchmark run and queue its local worker job (admin)",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def create_benchmark(
    body: BenchmarkCreateRequest, admin: Admin, repos: Repos
) -> BenchmarkRunView:
    return await service.create_benchmark(repos, user_id=admin.user_id, request=body)


@router.get(
    BENCHMARK_LIST.path,
    response_model=BenchmarkRunListResponse,
    summary="List benchmark runs, newest first (admin)",
    responses=errors(*AUTHED),
)
async def list_benchmarks(
    admin: Admin,
    repos: Repos,
    target: str | None = None,
    quiz_id: str | None = None,
    mode: BenchmarkMode | None = None,
    provider: str | None = None,
    execution_status: ExecutionStatus | None = None,
    evaluation_status: EvaluationStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> BenchmarkRunListResponse:
    return await service.list_benchmarks(
        repos,
        user_id=admin.user_id,
        target_slug=target,
        quiz_id=quiz_id,
        mode=mode,
        provider=provider,
        execution_status=execution_status,
        evaluation_status=evaluation_status,
        limit=limit,
    )


@router.get(
    BENCHMARK_GET.path,
    response_model=BenchmarkRunView,
    summary="Get benchmark run details (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_benchmark(benchmark_id: UUID, admin: Admin, repos: Repos) -> BenchmarkRunView:
    return await service.get_benchmark(repos, user_id=admin.user_id, benchmark_id=benchmark_id)


@router.post(
    BENCHMARK_CANCEL.path,
    response_model=BenchmarkRunView,
    summary="Cancel a queued or running benchmark (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def cancel_benchmark(
    benchmark_id: UUID,
    admin: Admin,
    repos: Repos,
    body: Annotated[BenchmarkCancelRequest | None, Body()] = None,
) -> BenchmarkRunView:
    return await service.cancel_benchmark(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id, request=body
    )


@router.get(
    BENCHMARK_RESULTS.path,
    response_model=BenchmarkResultsResponse,
    summary="Get persisted questions, AI answers and evaluation status (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_benchmark_results(
    benchmark_id: UUID, admin: Admin, repos: Repos
) -> BenchmarkResultsResponse:
    return await service.get_benchmark_results(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id
    )


@router.get(
    BENCHMARK_EVENTS.path,
    response_model=BenchmarkEventListResponse,
    summary="Get benchmark timeline events (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_benchmark_events(
    benchmark_id: UUID,
    admin: Admin,
    repos: Repos,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> BenchmarkEventListResponse:
    return await service.get_benchmark_events(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id, limit=limit
    )


@router.get(
    BENCHMARK_METRICS.path,
    response_model=BenchmarkMetricsSummary,
    summary="Get benchmark latency, modality and evaluation metrics (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_benchmark_metrics(
    benchmark_id: UUID, admin: Admin, repos: Repos
) -> BenchmarkMetricsSummary:
    return await service.get_benchmark_metrics(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id
    )


@router.post(
    BENCHMARK_SYNC_GRADES.path,
    response_model=BenchmarkSyncGradesResponse,
    status_code=BENCHMARK_SYNC_GRADES.success_status,
    summary="Queue deferred Moodle grade sync without re-running the quiz (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def sync_benchmark_grades(
    benchmark_id: UUID,
    admin: Admin,
    repos: Repos,
    body: Annotated[BenchmarkSyncGradesRequest | None, Body()] = None,
) -> BenchmarkSyncGradesResponse:
    return await service.request_grade_sync(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id, request=body
    )


@router.post(
    BENCHMARK_IMPORT_KEYS.path,
    response_model=BenchmarkResultsResponse,
    summary="Import official/manual answer keys and recalculate metrics (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def import_benchmark_answer_keys(
    benchmark_id: UUID,
    body: ManualAnswerKeyImportRequest,
    admin: Admin,
    repos: Repos,
) -> BenchmarkResultsResponse:
    return await service.import_answer_keys(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id, request=body
    )


@router.post(
    BENCHMARK_MANUAL_GRADE.path,
    response_model=BenchmarkResultsResponse,
    summary=(
        "Apply manual question grades (including partial credit) and recalculate metrics (admin)"
    ),
    responses=errors(*AUTHED, 404, 413),
)
async def manual_grade_benchmark(
    benchmark_id: UUID,
    body: ManualGradeUpdateRequest,
    admin: Admin,
    repos: Repos,
) -> BenchmarkResultsResponse:
    return await service.apply_manual_grades(
        repos, user_id=admin.user_id, benchmark_id=benchmark_id, request=body
    )


@router.post(
    BENCHMARK_WORKER_SYNC.path,
    response_model=BenchmarkWorkerSyncAck,
    summary="Idempotent outbox batch sync from local worker (worker)",
    responses=errors(*AUTHED, 404, 413),
)
async def worker_sync_benchmark(
    benchmark_id: UUID,
    body: BenchmarkWorkerSyncRequest,
    worker: Worker,
    repos: Repos,
) -> BenchmarkWorkerSyncAck:
    return await service.worker_sync_benchmark(
        repos, identity=worker.identity, benchmark_id=benchmark_id, request=body
    )
