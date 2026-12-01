"""Authorization dependencies, one per ``ponki_contracts.routes.Access`` level.

``lease_holder`` is ``require_worker`` plus the lease check performed atomically by the
repository (assigned worker + lease token + unexpired), which raises ``LEASE_LOST``.
"""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ponki_api.dependencies.core import AppSettings, RepoScope
from ponki_api.errors import ApiError, unauthenticated
from ponki_api.security.auth import (
    AdminPrincipal,
    Principal,
    WorkerPrincipal,
    authenticate,
    parse_bearer,
)
from ponki_contracts.auth import Role, token_role
from ponki_contracts.errors import ErrorCode

# Only used to publish the security scheme in OpenAPI; parsing is done by parse_bearer.
bearer_scheme = HTTPBearer(
    auto_error=False,
    bearerFormat="opaque (pka_… admin, pkw_… worker)",
    description="Opaque bearer token. Admin tokens start with pka_, worker tokens with pkw_.",
)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]


async def get_principal(
    request: Request, _creds: Credentials, settings: AppSettings, repo_scope: RepoScope
) -> Principal:
    token = parse_bearer(request.headers.get("Authorization"))
    if token is None:
        raise unauthenticated()
    # Only worker tokens need the database; admin tokens are verified against settings.
    worker_tokens = None
    if token_role(token) is Role.WORKER:
        worker_tokens = (await repo_scope.get()).worker_tokens
    principal = await authenticate(token, settings=settings, worker_tokens=worker_tokens)
    if principal is None:
        raise unauthenticated()
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def require_admin(principal: CurrentPrincipal) -> AdminPrincipal:
    if not isinstance(principal, AdminPrincipal):
        raise ApiError(ErrorCode.FORBIDDEN, "admin credential required")
    return principal


async def require_worker(principal: CurrentPrincipal) -> WorkerPrincipal:
    if not isinstance(principal, WorkerPrincipal):
        raise ApiError(ErrorCode.FORBIDDEN, "worker credential required")
    return principal


async def require_worker_self(
    request: Request, worker: Annotated[WorkerPrincipal, Depends(require_worker)]
) -> WorkerPrincipal:
    raw = request.path_params.get("worker_id", "")
    try:
        same = UUID(str(raw)) == worker.worker_id
    except ValueError:
        same = False
    if not same:
        raise ApiError(ErrorCode.FORBIDDEN, "worker may only act on itself")
    return worker


Admin = Annotated[AdminPrincipal, Depends(require_admin)]
Worker = Annotated[WorkerPrincipal, Depends(require_worker)]
WorkerSelf = Annotated[WorkerPrincipal, Depends(require_worker_self)]
LeaseHolder = Worker
