"""Dashboard sessions against real PostgreSQL (ADR-0029)."""

import asyncio
from datetime import timedelta

import pytest

from ponki_api.repositories.postgres.sessions import PostgresSessionRepository

pytestmark = pytest.mark.postgres

MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)


async def test_only_one_of_two_concurrent_exchanges_wins(repos, user_id, pg_connect):
    await repos.sessions.create_code(user_id=user_id, code_hash="a" * 64, ttl=MINUTE)
    rivals = [PostgresSessionRepository(await pg_connect()) for _ in range(4)]
    results = await asyncio.gather(
        *(r.redeem("a" * 64, token_hash=str(i) * 64, ttl=DAY) for i, r in enumerate(rivals))
    )
    assert sum(r is not None for r in results) == 1


async def test_expiry_voiding_and_revocation(repos, conn, user_id):
    s = repos.sessions
    await s.create_code(user_id=user_id, code_hash="a" * 64, ttl=MINUTE)
    await s.create_code(user_id=user_id, code_hash="b" * 64, ttl=MINUTE)
    assert await s.redeem("a" * 64, token_hash="1" * 64, ttl=DAY) is None  # voided
    assert await s.redeem("b" * 64, token_hash="1" * 64, ttl=DAY) is not None
    found = await s.resolve("1" * 64)
    assert found.user_id == user_id

    # A later code must not close sessions that are already open.
    await s.create_code(user_id=user_id, code_hash="c" * 64, ttl=timedelta(0))
    assert await s.redeem("c" * 64, token_hash="2" * 64, ttl=DAY) is None  # expired
    assert await s.resolve("1" * 64) is not None

    assert await s.revoke(found.session_id, user_id=user_id) == 1
    assert await s.revoke(found.session_id, user_id=user_id) == 0
    assert await s.resolve("1" * 64) is None

    await s.create_code(user_id=user_id, code_hash="d" * 64, ttl=MINUTE)
    await s.redeem("d" * 64, token_hash="3" * 64, ttl=DAY)
    await s.create_code(user_id=user_id, code_hash="e" * 64, ttl=MINUTE)
    assert await s.revoke_all(user_id=user_id) == 1  # unused codes are voided, not counted
    assert await s.redeem("e" * 64, token_hash="4" * 64, ttl=DAY) is None

    await s.create_code(user_id=user_id, code_hash="f" * 64, ttl=MINUTE)
    await s.redeem("f" * 64, token_hash="5" * 64, ttl=DAY)
    await conn.execute(
        "UPDATE dashboard_sessions SET expires_at = now() WHERE redeemed_at IS NOT NULL"
    )
    assert await s.resolve("5" * 64) is None
