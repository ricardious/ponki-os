from fastapi import APIRouter

from ponki_contracts.routes import HEALTH
from ponki_contracts.workers import HealthResponse

router = APIRouter(tags=["system"])


@router.get(HEALTH.path, response_model=HealthResponse, summary="Liveness probe (public)")
async def health() -> HealthResponse:
    """Minimal and dependency-free: never reveals database or configuration details."""
    return HealthResponse()
