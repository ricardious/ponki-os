"""HTTP routes. Paths, methods, status codes and models come from ``ponki_contracts.routes``."""

from fastapi import APIRouter

from ponki_api.routes import benchmarks, health, jobs, system, workers

ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    system.router,
    workers.router,
    jobs.router,
    benchmarks.router,
)
