"""End-to-end echo flow through the real app, asyncpg pool and PostgreSQL.

Requires ``PONKI_TEST_DATABASE_URL`` (disposable database), the Alembic migrations and the
asyncpg repositories (PostgreSQL workstream). Each test migrates its own throw-away schema
and the API pool is pinned to it with ``search_path``.
"""

import argparse
import asyncio
import uuid
from pathlib import Path

import asyncpg
import pytest
from fastapi.testclient import TestClient

from ponki_api.asgi import create_local_app
from ponki_api.security.tokens import generate_token, hash_token
from ponki_api.settings import Settings
from ponki_contracts.auth import Role

pytestmark = pytest.mark.postgres

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
PEPPER = "e2e-test-only-pepper-not-a-secret-0123456789"


@pytest.fixture
def migrated_schema(pg_url: str, pg_schema: str) -> str:
    pytest.importorskip("ponki_api.repositories.postgres")
    alembic_command = pytest.importorskip("alembic.command")
    alembic_config = pytest.importorskip("alembic.config")
    if not ALEMBIC_INI.exists():
        pytest.skip("Alembic migrations not available on this branch")
    cfg = alembic_config.Config(str(ALEMBIC_INI))
    cfg.cmd_opts = argparse.Namespace(x=[f"url={pg_url}", f"schema={pg_schema}"])
    alembic_command.upgrade(cfg, "head")
    return pg_schema


def _create_admin_user(pg_url: str, schema: str) -> uuid.UUID:
    async def insert() -> uuid.UUID:
        conn = await asyncpg.connect(pg_url, server_settings={"search_path": schema})
        try:
            return await conn.fetchval(
                "INSERT INTO users (name, email) VALUES ('Admin', $1) RETURNING id",
                f"admin-{uuid.uuid4().hex[:8]}@example.test",
            )
        finally:
            await conn.close()

    return asyncio.run(insert())


def test_echo_flow_through_api_and_postgres(pg_url: str, migrated_schema: str) -> None:
    admin_token = generate_token(Role.ADMIN)
    settings = Settings(
        token_pepper=PEPPER,
        admin_token_hash=hash_token(admin_token, PEPPER.encode()),
        admin_user_id=_create_admin_user(pg_url, migrated_schema),
    )
    app = create_local_app(
        settings,
        database_url=pg_url,
        server_settings={"search_path": migrated_schema},
        max_size=4,
    )
    admin = {"Authorization": f"Bearer {admin_token}"}

    with TestClient(app) as client:
        status = client.get("/api/v1/status", headers=admin).json()
        assert status["database"] == "ok"

        reg = client.post(
            "/api/v1/workers/register",
            json={"name": "e2e-worker", "capabilities": ["echo", "agent_antigravity"]},
            headers=admin,
        )
        assert reg.status_code == 201, reg.text
        worker_id = reg.json()["worker"]["id"]
        worker = {"Authorization": f"Bearer {reg.json()['token']}"}
        hb = client.post(f"/api/v1/workers/{worker_id}/heartbeat", json={}, headers=worker)
        assert hb.status_code == 200, hb.text

        body = {"type": "echo", "payload": {"message": "hola"}, "idempotency_key": "e2e-1"}
        created = client.post("/api/v1/jobs", json=body, headers=admin)
        assert created.status_code == 201, created.text
        replay = client.post("/api/v1/jobs", json=body, headers=admin)
        assert replay.status_code == 200
        job_id = created.json()["id"]

        claim = client.post("/api/v1/jobs/claim", json={}, headers=worker).json()
        assert claim["job"]["id"] == job_id
        lease = claim["job"]["lease"]["token"]

        # Another enrolled worker of the same user cannot finish it.
        intruder_reg = client.post(
            "/api/v1/workers/register",
            json={"name": "intruder", "capabilities": ["echo"]},
            headers=admin,
        ).json()
        intruder = {"Authorization": f"Bearer {intruder_reg['token']}"}
        stolen = client.post(
            f"/api/v1/jobs/{job_id}/complete",
            json={"lease_token": lease, "result": {"message": "pwned"}},
            headers=intruder,
        )
        assert stolen.status_code == 409
        assert stolen.json()["error"]["code"] == "LEASE_LOST"

        renew = client.post(
            f"/api/v1/jobs/{job_id}/heartbeat", json={"lease_token": lease}, headers=worker
        )
        assert renew.status_code == 200, renew.text
        done = client.post(
            f"/api/v1/jobs/{job_id}/complete",
            json={"lease_token": lease, "result": {"message": "hola"}},
            headers=worker,
        )
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "COMPLETED"
        again = client.post(
            f"/api/v1/jobs/{job_id}/complete",
            json={"lease_token": lease, "result": {"message": "hola"}},
            headers=worker,
        )
        assert again.status_code == 200
        assert again.json() == done.json()

        final = client.get(f"/api/v1/jobs/{job_id}", headers=admin).json()
        assert final["status"] == "COMPLETED"
        assert final["result"] == {"message": "hola"}
        assert final["attempts"] == 1
        assert "lease_token" not in final

        workers = client.get("/api/v1/workers", headers=admin).json()["items"]
        assert {w["name"] for w in workers} == {"e2e-worker", "intruder"}
        status = client.get("/api/v1/status", headers=admin).json()
        assert status["jobs_by_status"]["COMPLETED"] == 1
        assert status["workers_online"] == 1

        created = client.post(
            "/api/v1/jobs",
            json={"type": "agent_antigravity", "payload": {"prompt": "hello"}},
            headers=admin,
        )
        assert created.status_code == 201, created.text
        assert created.json()["required_capabilities"] == ["agent_antigravity"]
        assert client.post("/api/v1/jobs/claim", json={}, headers=intruder).json()["job"] is None
        claimed = client.post("/api/v1/jobs/claim", json={}, headers=worker).json()
        assert claimed["job"]["id"] == created.json()["id"]
