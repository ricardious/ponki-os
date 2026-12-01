"""FastAPI application factory.

Foundation skeleton: only ``/health`` is wired so the packaging of the API together with
``ponki_contracts`` can be verified under Pywrangler. The backend workstream adds the
routes declared in ``ponki_contracts.routes.ROUTES``.
"""

from fastapi import FastAPI

from ponki_contracts import CONTRACTS_VERSION
from ponki_contracts.routes import HEALTH
from ponki_contracts.workers import HealthResponse


def create_app() -> FastAPI:
    app = FastAPI(
        title="PonkiOS API",
        version=CONTRACTS_VERSION,
        # Interactive docs are disabled by default; the backend enables them only behind
        # admin auth or in local development.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get(HEALTH.path, response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse()

    return app


app = create_app()
