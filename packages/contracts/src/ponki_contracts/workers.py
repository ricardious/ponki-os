"""Worker enrollment, heartbeat and system status contracts."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from ponki_contracts.auth import DEFAULT_WORKER_TOKEN_TTL_DAYS, MAX_WORKER_TOKEN_TTL_DAYS
from ponki_contracts.common import RequestModel, ResponseModel, UtcDateTime
from ponki_contracts.jobs import Capability

# Idle workers in eco mode contact the API only this often, so a scale-to-zero database can
# suspend between polls (ADR-0008).
ECO_POLL_INTERVAL_SECONDS = 1800
# A worker is "online" if its last heartbeat is younger than this. Derived, never stored.
# Must exceed one eco interval plus polling jitter (10 %) and a slow request.
WORKER_ONLINE_WINDOW_SECONDS = 2100
DEFAULT_POLL_INTERVAL_SECONDS = 15
MAX_POLL_INTERVAL_SECONDS = 300


class WorkerRegisterRequest(RequestModel):
    """``POST /api/v1/workers/register`` — requires an **admin** token (enrollment is an
    administrative act). Returns the worker token exactly once."""

    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._\-]*$")
    capabilities: list[Capability] = Field(min_length=1)
    token_ttl_days: int = Field(
        default=DEFAULT_WORKER_TOKEN_TTL_DAYS, ge=1, le=MAX_WORKER_TOKEN_TTL_DAYS
    )

    @model_validator(mode="after")
    def _unique_capabilities(self) -> Self:
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("capabilities must be unique")
        return self


class WorkerView(ResponseModel):
    id: UUID
    name: str
    capabilities: list[Capability]
    enabled: bool
    online: bool = Field(description="Derived from last_heartbeat and the online window.")
    last_heartbeat: UtcDateTime | None
    created_at: UtcDateTime


class WorkerRegisterResponse(ResponseModel):
    worker: WorkerView
    token: str = Field(description="Plaintext worker token. Shown once; store it locally.")
    token_expires_at: UtcDateTime


class WorkerListResponse(ResponseModel):
    items: list[WorkerView]


class WorkerHeartbeatRequest(RequestModel):
    """``POST /api/v1/workers/{id}/heartbeat`` — ``{id}`` must equal the token's worker."""

    agent_version: str | None = Field(default=None, max_length=64)
    running_jobs: int = Field(default=0, ge=0, le=1000)


class WorkerHeartbeatResponse(ResponseModel):
    server_time: UtcDateTime
    poll_interval_seconds: int = Field(gt=0, le=MAX_POLL_INTERVAL_SECONDS)


class HealthResponse(ResponseModel):
    """``GET /health`` — public, minimal, no dependency details."""

    status: Literal["ok"] = "ok"


class StatusResponse(ResponseModel):
    """``GET /api/v1/status`` (admin)."""

    api_version: str
    contracts_version: str
    database: Literal["ok", "unavailable"]
    server_time: UtcDateTime
    workers_online: int = Field(ge=0)
    jobs_by_status: dict[str, int]
