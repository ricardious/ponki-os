"""ConnectionProviders and the deployable app factories, with test doubles (no database)."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ponki_api.asgi import create_local_app, create_workers_app
from ponki_api.connections import HyperdriveConnectionProvider, PoolConnectionProvider
from ponki_api.repositories.errors import DatabaseUnavailableError

DSN = "postgresql://user:s3cret@db.invalid:5432/app"


class FakeConn:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class FakePool:
    def __init__(self) -> None:
        self.closed = False
        self.acquired: list[FakeConn] = []
        self.released: list[FakeConn] = []

    def acquire(self):
        pool = self

        class Ctx:
            async def __aenter__(self):
                conn = FakeConn()
                pool.acquired.append(conn)
                return conn

            async def __aexit__(self, *exc):
                pool.released.append(pool.acquired[-1])

        return Ctx()

    async def close(self) -> None:
        self.closed = True


class PoolCreator:
    def __init__(self, fail: int = 0) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail
        self.pool = FakePool()

    async def __call__(self, dsn, **options):
        self.calls.append((dsn, options))
        if self.fail:
            self.fail -= 1
            raise ConnectionRefusedError("refused")
        return self.pool


# ---------------------------------------------------------------- pool provider


async def test_pool_provider_starts_acquires_releases_and_closes():
    creator = PoolCreator()
    provider = PoolConnectionProvider(
        DSN, max_size=4, server_settings={"search_path": "s"}, create_pool=creator
    )
    await provider.start()
    await provider.start()  # idempotent
    assert len(creator.calls) == 1
    dsn, options = creator.calls[0]
    assert dsn == DSN
    assert options == {
        "min_size": 1,
        "max_size": 4,
        "timeout": 10.0,
        "server_settings": {"search_path": "s"},
    }
    async with provider.acquire() as conn:
        assert isinstance(conn, FakeConn)
    assert creator.pool.released == [conn]
    with pytest.raises(RuntimeError, match="boom"):
        async with provider.acquire():
            raise RuntimeError("boom")
    assert len(creator.pool.released) == 2  # released even when the body fails
    await provider.close()
    assert creator.pool.closed
    with pytest.raises(DatabaseUnavailableError):
        async with provider.acquire():
            pass


async def test_pool_provider_maps_connect_errors_and_retries_lazily():
    creator = PoolCreator(fail=1)
    provider = PoolConnectionProvider(DSN, create_pool=creator)
    with pytest.raises(DatabaseUnavailableError) as exc:
        await provider.start()
    assert "s3cret" not in str(exc.value)
    assert not provider.started
    async with provider.acquire():  # lazy retry succeeds
        pass
    assert provider.started


def test_pool_provider_validates_and_hides_dsn():
    with pytest.raises(ValueError, match="dsn"):
        PoolConnectionProvider("")
    with pytest.raises(ValueError, match="pool size"):
        PoolConnectionProvider(DSN, min_size=5, max_size=2)
    assert "s3cret" not in repr(PoolConnectionProvider(DSN))


async def test_pool_lifespan_tolerates_database_down(caplog):
    creator = PoolCreator(fail=1)
    provider = PoolConnectionProvider(DSN, create_pool=creator)
    async with provider.lifespan(object()):
        assert not provider.started
    assert "s3cret" not in caplog.text
    assert "database unavailable at startup" in caplog.text


# ---------------------------------------------------------------- hyperdrive provider


def binding(**overrides):
    values = {
        "host": "hd.local",
        "port": "5432",
        "user": "app",
        "password": "pw",
        "database": "ponki",
    }
    return SimpleNamespace(**(values | overrides))


class Connector:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.conns: list[FakeConn] = []
        self.fail = fail

    async def __call__(self, **options):
        self.calls.append(options)
        if self.fail:
            raise OSError("unreachable")
        conn = FakeConn()
        self.conns.append(conn)
        return conn


async def test_hyperdrive_provider_opens_one_connection_per_acquire_and_closes_it():
    connect = Connector()
    provider = HyperdriveConnectionProvider(binding(), connect=connect)
    async with provider.acquire() as first:
        assert not first.closed
    with pytest.raises(RuntimeError):
        async with provider.acquire():
            raise RuntimeError("handler failed")
    assert len(connect.conns) == 2
    assert all(c.closed for c in connect.conns)
    assert connect.calls[0] == {
        "host": "hd.local",
        "port": 5432,
        "user": "app",
        "password": "pw",
        "database": "ponki",
        "ssl": False,
        "timeout": 10.0,
    }
    assert "pw" not in repr(provider)


async def test_hyperdrive_statement_cache_option_and_errors():
    connect = Connector()
    provider = HyperdriveConnectionProvider(binding(), connect=connect, statement_cache_size=0)
    async with provider.acquire():
        pass
    assert connect.calls[0]["statement_cache_size"] == 0
    failing = HyperdriveConnectionProvider(binding(), connect=Connector(fail=True))
    with pytest.raises(DatabaseUnavailableError):
        async with failing.acquire():
            pass


# ---------------------------------------------------------------- app factories


class RecordingFactory:
    """Stands in for PostgresRepositoryFactory: records the provider, yields fakes."""

    def __init__(self, provider, repos_factory) -> None:
        self.provider = provider
        self._repos_factory = repos_factory

    def __call__(self):
        @asynccontextmanager
        async def open_():
            async with self.provider.acquire(), self._repos_factory() as repos:
                yield repos

        return open_()


def test_local_app_requires_database_url(monkeypatch, settings):
    monkeypatch.delenv("PONKI_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="PONKI_DATABASE_URL"):
        create_local_app(settings)


def test_local_app_opens_pool_in_lifespan(monkeypatch, settings, admin, store, repo_factory):
    creator = PoolCreator()
    monkeypatch.setattr("asyncpg.create_pool", creator)
    monkeypatch.setenv("PONKI_DATABASE_URL", DSN)
    built = []

    def build(provider):
        built.append(RecordingFactory(provider, repo_factory))
        return built[0]

    app = create_local_app(settings, build_factory=build)
    assert isinstance(built[0].provider, PoolConnectionProvider)
    with TestClient(app) as client:
        assert creator.calls[0][0] == DSN
        resp = client.get("/api/v1/workers", headers=admin)
        assert resp.status_code == 200
        assert len(creator.pool.acquired) == 1
        assert creator.pool.released == creator.pool.acquired
    assert creator.pool.closed


def test_workers_app_uses_hyperdrive_binding_per_request(
    monkeypatch, settings, admin, repo_factory
):
    connect = Connector()
    monkeypatch.setattr("asyncpg.connect", connect)
    providers = []

    def build(provider):
        providers.append(provider)
        return RecordingFactory(provider, repo_factory)

    app = create_workers_app(settings, build_factory=build)
    env = SimpleNamespace(HYPERDRIVE=binding())

    async def with_env(scope, receive, send):
        scope["env"] = env
        await app(scope, receive, send)

    client = TestClient(with_env)
    for _ in range(2):
        assert client.get("/api/v1/workers", headers=admin).status_code == 200
    assert len(providers) == 2  # a new provider (and connection) per request
    assert len(connect.conns) == 2
    assert all(c.closed for c in connect.conns)
    assert client.get("/health").status_code == 200
    assert len(connect.conns) == 2  # health never opens a connection


def test_workers_app_without_binding_is_503(settings, admin):
    client = TestClient(create_workers_app(settings), raise_server_exceptions=False)
    resp = client.get("/api/v1/workers", headers=admin)
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_workers_app_reads_settings_from_env(monkeypatch, admin_token, repo_factory, settings):
    monkeypatch.setattr("asyncpg.connect", Connector())
    app = create_workers_app(build_factory=lambda p: RecordingFactory(p, repo_factory))
    env = SimpleNamespace(
        HYPERDRIVE=binding(),
        PONKI_TOKEN_PEPPER=settings.token_pepper.get_secret_value(),
        PONKI_ADMIN_TOKEN_HASH=settings.admin_token_hash.get_secret_value(),
        PONKI_ADMIN_USER_ID=str(settings.admin_user_id),
    )

    async def with_env(scope, receive, send):
        scope["env"] = env
        await app(scope, receive, send)

    client = TestClient(with_env, raise_server_exceptions=False)
    resp = client.get("/api/v1/status", headers={"Authorization": f"Bearer {admin_token}"})
    assert resp.status_code == 200
    assert resp.json()["database"] == "ok"
