"""HTTP routes. Paths, methods, status codes and models come from ``ponki_contracts.routes``."""

from fastapi import APIRouter

from ponki_api.routes import health, jobs, quizzes, sessions, system, workers

ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    system.router,
    sessions.router,
    workers.router,
    jobs.router,
    quizzes.router,
)
