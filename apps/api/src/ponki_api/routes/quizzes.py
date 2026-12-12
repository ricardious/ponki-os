"""FastAPI routes for Moodle AI Quiz Engine (ADR-0027)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query

from ponki_api.dependencies.auth import Admin, Worker
from ponki_api.dependencies.core import Repos
from ponki_api.routes._docs import AUTHED, errors
from ponki_api.services import quizzes as service
from ponki_contracts.quizzes import (
    EvaluationStatus,
    ExecutionStatus,
    ManualAnswerKeyImportRequest,
    ManualGradeUpdateRequest,
    QuizCancelRequest,
    QuizCompareResponse,
    QuizCreateRequest,
    QuizEventListResponse,
    QuizMetricsSummary,
    QuizMode,
    QuizResolveUrlRequest,
    QuizResolveUrlResponse,
    QuizResultsResponse,
    QuizRunListResponse,
    QuizRunView,
    QuizSyncGradesRequest,
    QuizSyncGradesResponse,
    QuizTargetCreateRequest,
    QuizTargetListResponse,
    QuizTargetStatusUpdateRequest,
    QuizTargetView,
    QuizUserDefaults,
    QuizUserDefaultsUpdateRequest,
    QuizWorkerSyncAck,
    QuizWorkerSyncRequest,
)
from ponki_contracts.routes import (
    QUIZ_CANCEL,
    QUIZ_COMPARE,
    QUIZ_CREATE,
    QUIZ_DEFAULTS_GET,
    QUIZ_DEFAULTS_PUT,
    QUIZ_EVENTS,
    QUIZ_GET,
    QUIZ_IMPORT_KEYS,
    QUIZ_LIST,
    QUIZ_MANUAL_GRADE,
    QUIZ_METRICS,
    QUIZ_RESOLVE_URL,
    QUIZ_RESULTS,
    QUIZ_SYNC_GRADES,
    QUIZ_TARGET_CREATE,
    QUIZ_TARGET_LIST,
    QUIZ_TARGET_STATUS,
    QUIZ_TARGET_WORKER_STATUS,
    QUIZ_WORKER_SYNC,
)

router = APIRouter(tags=["quizzes"])


@router.post(
    QUIZ_TARGET_CREATE.path,
    response_model=QuizTargetView,
    status_code=QUIZ_TARGET_CREATE.success_status,
    summary="Register or update an authorized Moodle lab target (admin)",
    responses=errors(*AUTHED, 413),
)
async def create_quiz_target(
    body: QuizTargetCreateRequest, admin: Admin, repos: Repos
) -> QuizTargetView:
    return await service.register_target(repos, user_id=admin.user_id, request=body)


@router.get(
    QUIZ_TARGET_LIST.path,
    response_model=QuizTargetListResponse,
    summary="List registered authorized Moodle lab targets (admin)",
    responses=errors(*AUTHED),
)
async def list_quiz_targets(admin: Admin, repos: Repos) -> QuizTargetListResponse:
    return await service.list_targets(repos, user_id=admin.user_id)


@router.post(
    QUIZ_TARGET_STATUS.path,
    response_model=QuizTargetView,
    summary="Update Moodle connection status (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def update_quiz_target_status(
    slug: str, body: QuizTargetStatusUpdateRequest, admin: Admin, repos: Repos
) -> QuizTargetView:
    return await service.update_target_status(repos, user_id=admin.user_id, slug=slug, request=body)


@router.post(
    QUIZ_TARGET_WORKER_STATUS.path,
    response_model=QuizTargetView,
    summary="Report Moodle connection status from local worker (worker)",
    responses=errors(*AUTHED, 404, 413),
)
async def worker_update_quiz_target_status(
    slug: str, body: QuizTargetStatusUpdateRequest, worker: Worker, repos: Repos
) -> QuizTargetView:
    return await service.update_target_status(
        repos, user_id=worker.identity.user_id, slug=slug, request=body
    )


@router.get(
    QUIZ_DEFAULTS_GET.path,
    response_model=QuizUserDefaults,
    summary="Get per-user default quiz configuration (admin)",
    responses=errors(*AUTHED),
)
async def get_quiz_defaults(admin: Admin, repos: Repos) -> QuizUserDefaults:
    return await service.get_user_defaults(repos, user_id=admin.user_id)


@router.put(
    QUIZ_DEFAULTS_PUT.path,
    response_model=QuizUserDefaults,
    summary="Save per-user default quiz configuration (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def update_quiz_defaults(
    body: QuizUserDefaultsUpdateRequest, admin: Admin, repos: Repos
) -> QuizUserDefaults:
    return await service.update_user_defaults(repos, user_id=admin.user_id, request=body)


@router.post(
    QUIZ_RESOLVE_URL.path,
    response_model=QuizResolveUrlResponse,
    summary="Parse and validate a Moodle quiz URL against registered targets (admin)",
    responses=errors(*AUTHED, 413),
)
async def resolve_quiz_url(
    body: QuizResolveUrlRequest, admin: Admin, repos: Repos
) -> QuizResolveUrlResponse:
    return await service.resolve_moodle_url(repos, user_id=admin.user_id, request=body)


@router.get(
    QUIZ_COMPARE.path,
    response_model=QuizCompareResponse,
    summary="Compare quiz runs across models, providers and modes (admin)",
    responses=errors(*AUTHED),
)
async def compare_quizzes(
    admin: Admin,
    repos: Repos,
    quiz_id: str | None = None,
    target: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> QuizCompareResponse:
    return await service.compare_quizzes(
        repos, user_id=admin.user_id, quiz_id=quiz_id, target_slug=target, limit=limit
    )


@router.post(
    QUIZ_CREATE.path,
    response_model=QuizRunView,
    status_code=QUIZ_CREATE.success_status,
    summary="Create a quiz run and queue its local worker job (admin)",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def create_quiz_run(body: QuizCreateRequest, admin: Admin, repos: Repos) -> QuizRunView:
    return await service.create_quiz_run(repos, user_id=admin.user_id, request=body)


@router.get(
    QUIZ_LIST.path,
    response_model=QuizRunListResponse,
    summary="List quiz runs, newest first (admin)",
    responses=errors(*AUTHED),
)
async def list_quiz_runs(
    admin: Admin,
    repos: Repos,
    target: str | None = None,
    quiz_id: str | None = None,
    mode: QuizMode | None = None,
    provider: str | None = None,
    execution_status: ExecutionStatus | None = None,
    evaluation_status: EvaluationStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> QuizRunListResponse:
    return await service.list_quiz_runs(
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
    QUIZ_GET.path,
    response_model=QuizRunView,
    summary="Get quiz run details (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_quiz_run(run_id: UUID, admin: Admin, repos: Repos) -> QuizRunView:
    return await service.get_quiz_run(repos, user_id=admin.user_id, run_id=run_id)


@router.post(
    QUIZ_CANCEL.path,
    response_model=QuizRunView,
    summary="Cancel a queued or running quiz run (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def cancel_quiz_run(
    run_id: UUID,
    admin: Admin,
    repos: Repos,
    body: Annotated[QuizCancelRequest | None, Body()] = None,
) -> QuizRunView:
    return await service.cancel_quiz_run(repos, user_id=admin.user_id, run_id=run_id, request=body)


@router.get(
    QUIZ_RESULTS.path,
    response_model=QuizResultsResponse,
    summary="Get persisted questions, AI answers and evaluation status (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_quiz_results(run_id: UUID, admin: Admin, repos: Repos) -> QuizResultsResponse:
    return await service.get_quiz_results(repos, user_id=admin.user_id, run_id=run_id)


@router.get(
    QUIZ_EVENTS.path,
    response_model=QuizEventListResponse,
    summary="Get quiz run timeline events (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_quiz_events(
    run_id: UUID,
    admin: Admin,
    repos: Repos,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> QuizEventListResponse:
    return await service.get_quiz_events(repos, user_id=admin.user_id, run_id=run_id, limit=limit)


@router.get(
    QUIZ_METRICS.path,
    response_model=QuizMetricsSummary,
    summary="Get quiz latency, modality and evaluation metrics (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_quiz_metrics(run_id: UUID, admin: Admin, repos: Repos) -> QuizMetricsSummary:
    return await service.get_quiz_metrics(repos, user_id=admin.user_id, run_id=run_id)


@router.post(
    QUIZ_SYNC_GRADES.path,
    response_model=QuizSyncGradesResponse,
    status_code=QUIZ_SYNC_GRADES.success_status,
    summary="Queue deferred Moodle grade sync without re-running the quiz (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def sync_quiz_grades(
    run_id: UUID,
    admin: Admin,
    repos: Repos,
    body: Annotated[QuizSyncGradesRequest | None, Body()] = None,
) -> QuizSyncGradesResponse:
    return await service.request_grade_sync(
        repos, user_id=admin.user_id, run_id=run_id, request=body
    )


@router.post(
    QUIZ_IMPORT_KEYS.path,
    response_model=QuizResultsResponse,
    summary="Import official/manual answer keys and recalculate metrics (admin)",
    responses=errors(*AUTHED, 404, 413),
)
async def import_quiz_answer_keys(
    run_id: UUID,
    body: ManualAnswerKeyImportRequest,
    admin: Admin,
    repos: Repos,
) -> QuizResultsResponse:
    return await service.import_answer_keys(
        repos, user_id=admin.user_id, run_id=run_id, request=body
    )


@router.post(
    QUIZ_MANUAL_GRADE.path,
    response_model=QuizResultsResponse,
    summary=(
        "Apply manual question grades (including partial credit) and recalculate metrics (admin)"
    ),
    responses=errors(*AUTHED, 404, 413),
)
async def manual_grade_quiz(
    run_id: UUID,
    body: ManualGradeUpdateRequest,
    admin: Admin,
    repos: Repos,
) -> QuizResultsResponse:
    return await service.apply_manual_grades(
        repos, user_id=admin.user_id, run_id=run_id, request=body
    )


@router.post(
    QUIZ_WORKER_SYNC.path,
    response_model=QuizWorkerSyncAck,
    summary="Idempotent outbox batch sync from local worker (worker)",
    responses=errors(*AUTHED, 404, 413),
)
async def worker_sync_quiz(
    run_id: UUID,
    body: QuizWorkerSyncRequest,
    worker: Worker,
    repos: Repos,
) -> QuizWorkerSyncAck:
    return await service.worker_sync_quiz(
        repos, identity=worker.identity, run_id=run_id, request=body
    )
