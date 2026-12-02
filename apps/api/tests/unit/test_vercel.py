import ssl

import pytest
from fastapi.testclient import TestClient

from ponki_api.asgi import create_vercel_app
from ponki_api.connections import DirectConnectionProvider
from ponki_api.repositories.errors import DatabaseUnavailableError

REMOTE = "postgresql://ponki_app:hunter2@db.example.com/ponki?sslmode=disable"


class FakeConn:
    closed = False

    async def close(self):
        self.closed = True


async def test_connection_per_request_is_always_closed():
    opened = []

    async def connect(**options):
        opened.append((FakeConn(), options))
        return opened[-1][0]

    provider = DirectConnectionProvider(REMOTE, connect=connect)
    async with provider.acquire():
        pass
    with pytest.raises(RuntimeError, match="boom"):
        async with provider.acquire():
            raise RuntimeError("boom")
    assert len(opened) == 2
    assert all(conn.closed for conn, _ in opened)


async def test_remote_tls_is_verified_even_if_dsn_disables_it():
    seen = {}

    async def connect(**options):
        seen.update(options)
        return FakeConn()

    async with DirectConnectionProvider(REMOTE, connect=connect).acquire():
        pass
    assert seen["ssl"].verify_mode is ssl.CERT_REQUIRED
    assert seen["ssl"].check_hostname is True


async def test_connect_failure_is_unavailable_without_leaking_dsn():
    async def connect(**_):
        raise OSError("cannot reach hunter2")

    provider = DirectConnectionProvider(REMOTE, connect=connect)
    with pytest.raises(DatabaseUnavailableError) as info:
        async with provider.acquire():
            pass
    assert "hunter2" not in str(info.value) + repr(provider)


def test_app_without_secrets_boots_and_fails_closed(monkeypatch):
    for name in ("PONKI_DATABASE_URL", "PONKI_TOKEN_PEPPER", "PONKI_ADMIN_TOKEN_HASH"):
        monkeypatch.delenv(name, raising=False)
    client = TestClient(create_vercel_app(), raise_server_exceptions=False)
    assert client.get("/health").status_code == 200
    assert client.get("/docs").status_code == 404
    # Missing settings fail closed with 500 and never reach the database (settings.py).
    assert client.get("/api/v1/jobs").status_code == 500
