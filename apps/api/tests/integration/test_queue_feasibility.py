"""Foundation feasibility evidence: the PostgreSQL queue primitives behave as the contracts
require, using real concurrent asyncpg connections.

This uses a throw-away table, NOT the production schema. The PostgreSQL workstream
replaces it with Alembic migrations + repository tests, but must keep these guarantees.
"""

import asyncio
import uuid

import asyncpg
import pytest

pytestmark = pytest.mark.postgres

DDL = """
CREATE TABLE q (
    id uuid PRIMARY KEY,
    status text NOT NULL CHECK (status IN ('QUEUED','RUNNING','COMPLETED','FAILED','CANCELLED')),
    priority int NOT NULL,
    attempts int NOT NULL DEFAULT 0,
    max_attempts int NOT NULL DEFAULT 3,
    worker text,
    lease_token uuid,
    lease_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT lease_coherent CHECK (
        (status = 'RUNNING') = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL
                                AND worker IS NOT NULL)
    )
)
"""

CLAIM = """
WITH c AS (
    SELECT id FROM q
    WHERE status = 'QUEUED' AND attempts < max_attempts
    ORDER BY priority DESC, created_at, id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
UPDATE q SET status = 'RUNNING', attempts = attempts + 1, worker = $1,
             lease_token = $2, lease_expires_at = now() + make_interval(secs => $3)
FROM c WHERE q.id = c.id
RETURNING q.id
"""

COMPLETE = """
UPDATE q SET status = 'COMPLETED', lease_token = NULL, lease_expires_at = NULL
WHERE id = $1 AND status = 'RUNNING' AND worker = $2 AND lease_token = $3
  AND lease_expires_at > now()
"""

RECOVER = """
UPDATE q SET status = CASE WHEN attempts < max_attempts THEN 'QUEUED' ELSE 'FAILED' END,
             worker = NULL, lease_token = NULL, lease_expires_at = NULL
WHERE id IN (SELECT id FROM q WHERE status = 'RUNNING' AND lease_expires_at <= now()
             FOR UPDATE SKIP LOCKED)
"""


async def _setup(pg_connect, n_jobs: int) -> None:
    conn = await pg_connect()
    await conn.execute(DDL)
    for i in range(n_jobs):
        await conn.execute(
            "INSERT INTO q (id, status, priority) VALUES ($1, 'QUEUED', $2)", uuid.uuid4(), i
        )


async def test_two_connections_never_claim_the_same_job(pg_connect):
    await _setup(pg_connect, n_jobs=1)
    a, b = await pg_connect(), await pg_connect()

    tx_a = a.transaction()
    await tx_a.start()
    got_a = await a.fetchval(CLAIM, "worker-a", uuid.uuid4(), 60)
    # A holds the row lock (uncommitted). B must skip it instead of blocking or duplicating.
    got_b = await asyncio.wait_for(b.fetchval(CLAIM, "worker-b", uuid.uuid4(), 60), timeout=5)
    await tx_a.commit()

    assert got_a is not None
    assert got_b is None


async def test_concurrent_claims_distribute_distinct_jobs(pg_connect):
    await _setup(pg_connect, n_jobs=20)
    conns = [await pg_connect() for _ in range(5)]

    async def drain(conn, name: str) -> list[uuid.UUID]:
        claimed = []
        while (job := await conn.fetchval(CLAIM, name, uuid.uuid4(), 60)) is not None:
            claimed.append(job)
        return claimed

    results = await asyncio.gather(*(drain(c, f"w{i}") for i, c in enumerate(conns)))
    flat = [j for r in results for j in r]
    assert len(flat) == 20
    assert len(set(flat)) == 20


async def test_stale_lease_result_is_rejected_after_recovery(pg_connect):
    await _setup(pg_connect, n_jobs=1)
    conn = await pg_connect()
    old_token, new_token = uuid.uuid4(), uuid.uuid4()

    job = await conn.fetchval(CLAIM, "worker-a", old_token, 0.05)
    await asyncio.sleep(0.2)  # lease expires (DB clock)
    assert await conn.execute(COMPLETE, job, "worker-a", old_token) == "UPDATE 0"

    assert await conn.execute(RECOVER) == "UPDATE 1"
    assert await conn.fetchval("SELECT status FROM q WHERE id = $1", job) == "QUEUED"

    assert await conn.fetchval(CLAIM, "worker-b", new_token, 60) == job
    # Old worker comes back with its old token: rejected. New holder succeeds exactly once.
    assert await conn.execute(COMPLETE, job, "worker-a", old_token) == "UPDATE 0"
    assert await conn.execute(COMPLETE, job, "worker-b", new_token) == "UPDATE 1"
    assert await conn.execute(COMPLETE, job, "worker-b", new_token) == "UPDATE 0"
    row = await conn.fetchrow("SELECT status, attempts FROM q WHERE id = $1", job)
    assert (row["status"], row["attempts"]) == ("COMPLETED", 2)


async def test_lease_coherence_constraint(pg_connect):
    await _setup(pg_connect, n_jobs=0)
    conn = await pg_connect()

    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute(
            "INSERT INTO q (id, status, priority) VALUES ($1, 'RUNNING', 0)", uuid.uuid4()
        )
