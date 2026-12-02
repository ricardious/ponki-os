from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Query, Response

from ponki_api.dependencies.auth import Admin, LeaseHolder, Worker
from ponki_api.dependencies.core import Repos
from ponki_api.routes._docs import AUTHED, errors
from ponki_api.services import jobs as service
from ponki_contracts.jobs import (
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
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
    JobView,
)
from ponki_contracts.lifecycle import JobStatus
from ponki_contracts.routes import (
    JOB_APPROVE,
    JOB_ARTIFACTS,
    JOB_CANCEL,
    JOB_CLAIM,
    JOB_COMPLETE,
    JOB_CREATE,
    JOB_FAIL,
    JOB_GET,
    JOB_HEARTBEAT,
    JOB_LIST,
    JOB_REJECT,
)

router = APIRouter(tags=["jobs"])

MAX_CURSOR_LENGTH = 512


@router.post(
    JOB_CREATE.path,
    response_model=JobView,
    status_code=JOB_CREATE.success_status,
    summary="Create a job (admin). 200 on idempotent replay.",
    responses={200: {"model": JobView, "description": "Idempotent replay"}}
    | errors(*AUTHED, 409, 413),
)
async def create_job(
    body: JobCreateRequest, admin: Admin, repos: Repos, response: Response
) -> JobView:
    view, created = await service.create_job(repos, user_id=admin.user_id, request=body)
    if not created:
        response.status_code = 200
    return view


@router.get(
    JOB_LIST.path,
    response_model=JobListResponse,
    summary="List jobs (admin), newest first",
    responses=errors(*AUTHED),
)
async def list_jobs(
    admin: Admin,
    repos: Repos,
    status: JobStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIST_LIMIT)] = DEFAULT_LIST_LIMIT,
    cursor: Annotated[str | None, Query(min_length=1, max_length=MAX_CURSOR_LENGTH)] = None,
) -> JobListResponse:
    return await service.list_jobs(
        repos, user_id=admin.user_id, status=status, limit=limit, cursor=cursor
    )


# Declared before ``/jobs/{job_id}`` routes for readability; paths do not overlap anyway.
@router.post(
    JOB_CLAIM.path,
    response_model=JobClaimResponse,
    summary="Claim the next eligible job (worker). job=null when none.",
    responses=errors(*AUTHED, 413),
)
async def claim_job(body: JobClaimRequest, worker: Worker, repos: Repos) -> JobClaimResponse:
    return await service.claim_job(repos, identity=worker.identity, request=body)


@router.get(
    JOB_GET.path,
    response_model=JobView,
    summary="Get a job (admin)",
    responses=errors(*AUTHED, 404),
)
async def get_job(job_id: UUID, admin: Admin, repos: Repos) -> JobView:
    return await service.get_job(repos, user_id=admin.user_id, job_id=job_id)


@router.post(
    JOB_HEARTBEAT.path,
    response_model=JobHeartbeatResponse,
    summary="Renew this job's lease (lease holder)",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def heartbeat_job(
    job_id: UUID, body: JobHeartbeatRequest, worker: LeaseHolder, repos: Repos
) -> JobHeartbeatResponse:
    return await service.heartbeat_job(repos, identity=worker.identity, job_id=job_id, request=body)


@router.post(
    JOB_COMPLETE.path,
    response_model=JobAck,
    summary="Complete a job (lease holder). Replays return the same ack.",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def complete_job(
    job_id: UUID, body: JobCompleteRequest, worker: LeaseHolder, repos: Repos
) -> JobAck:
    return await service.complete_job(repos, identity=worker.identity, job_id=job_id, request=body)


@router.post(
    JOB_FAIL.path,
    response_model=JobAck,
    summary="Report a failure (lease holder). The server decides retry vs final.",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def fail_job(job_id: UUID, body: JobFailRequest, worker: LeaseHolder, repos: Repos) -> JobAck:
    return await service.fail_job(repos, identity=worker.identity, job_id=job_id, request=body)


@router.post(
    JOB_CANCEL.path,
    response_model=JobView,
    summary="Cancel a queued, running or waiting job (admin)",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def cancel_job(
    job_id: UUID,
    admin: Admin,
    repos: Repos,
    body: Annotated[JobCancelRequest | None, Body()] = None,
) -> JobView:
    return await service.cancel_job(repos, user_id=admin.user_id, job_id=job_id, request=body)


@router.get(
    JOB_ARTIFACTS.path,
    response_model=ArtifactListResponse,
    summary="List a job's artifact metadata (admin). Files stay on the worker.",
    responses=errors(*AUTHED, 404),
)
async def list_artifacts(job_id: UUID, admin: Admin, repos: Repos) -> ArtifactListResponse:
    return await service.list_artifacts(repos, user_id=admin.user_id, job_id=job_id)


@router.post(
    JOB_APPROVE.path,
    response_model=JobView,
    summary="Approve the exact result version reviewed (admin)",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def approve_job(
    job_id: UUID, body: JobDecisionRequest, admin: Admin, repos: Repos
) -> JobView:
    return await service.decide_job(
        repos, user_id=admin.user_id, job_id=job_id, approved=True, request=body
    )


@router.post(
    JOB_REJECT.path,
    response_model=JobView,
    summary="Reject the exact result version reviewed (admin)",
    responses=errors(*AUTHED, 404, 409, 413),
)
async def reject_job(job_id: UUID, body: JobDecisionRequest, admin: Admin, repos: Repos) -> JobView:
    return await service.decide_job(
        repos, user_id=admin.user_id, job_id=job_id, approved=False, request=body
    )
