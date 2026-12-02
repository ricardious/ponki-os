"""``ConnectionProvider`` implementations (ADR-0003).

* :class:`PoolConnectionProvider` — conventional CPython (uvicorn, tests): one asyncpg pool
  per process, created and closed by the FastAPI lifespan.
* :class:`HyperdriveConnectionProvider` — Cloudflare Python Workers: a fresh
  ``asyncpg.connect`` per request to the Hyperdrive binding, always closed in ``finally``.
  Hyperdrive pools to the origin, so nothing is kept between requests (no global pool).

* :class:`DirectConnectionProvider` — serverless CPython (Vercel, ADR-0008): one verified-TLS
  connection per request. Instances can be frozen between requests while the database
  suspends, so a pool would hand out dead connections.

No provider logs connection strings or credentials. Connection failures surface as
:class:`DatabaseUnavailableError` (HTTP 503).
"""

import asyncio
import logging
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import asyncpg

from ponki_api.repositories.errors import DatabaseUnavailableError

logger = logging.getLogger("ponki_api.db")

DEFAULT_CONNECT_TIMEOUT_SECONDS = 10.0

# Errors that mean "cannot reach / talk to PostgreSQL" (not query bugs).
CONNECT_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    TimeoutError,
    asyncpg.InterfaceError,
    asyncpg.PostgresConnectionError,
    asyncpg.InvalidAuthorizationSpecificationError,
    asyncpg.InvalidPasswordError,
    asyncpg.InvalidCatalogNameError,
    asyncpg.CannotConnectNowError,
    asyncpg.TooManyConnectionsError,
)

PoolCreator = Callable[..., Awaitable[Any]]
Connector = Callable[..., Awaitable[Any]]


async def _create_pool(dsn: str, **options: Any) -> Any:
    return await asyncpg.create_pool(dsn, **options)


async def _connect(**options: Any) -> Any:
    return await asyncpg.connect(**options)


class PoolConnectionProvider:
    """asyncpg pool behind the ``ConnectionProvider`` protocol.

    ``start()`` is called from the lifespan. If PostgreSQL is down at startup the app still
    boots (``/health`` keeps working) and the pool is created lazily on the next request.
    """

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
        server_settings: dict[str, str] | None = None,
        create_pool: PoolCreator | None = None,
    ) -> None:
        if not dsn:
            raise ValueError("database dsn is required")
        if not 0 <= min_size <= max_size or max_size < 1:
            raise ValueError("invalid pool size")
        self._dsn = dsn
        self._options: dict[str, Any] = {
            "min_size": min_size,
            "max_size": max_size,
            "timeout": connect_timeout,
        }
        if server_settings:
            self._options["server_settings"] = dict(server_settings)
        self._create_pool = create_pool or _create_pool
        self._pool: Any = None
        self._lock = asyncio.Lock()
        self._closed = False

    def __repr__(self) -> str:  # never include the DSN
        return f"PoolConnectionProvider(started={self._pool is not None})"

    @property
    def started(self) -> bool:
        return self._pool is not None

    async def start(self) -> None:
        async with self._lock:
            if self._closed:
                raise DatabaseUnavailableError("connection provider closed")
            if self._pool is not None:
                return
            try:
                self._pool = await self._create_pool(self._dsn, **self._options)
            except CONNECT_ERRORS as exc:
                raise DatabaseUnavailableError(type(exc).__name__) from None

    async def close(self) -> None:
        async with self._lock:
            self._closed = True
            pool, self._pool = self._pool, None
        if pool is not None:
            await pool.close()

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        if self._pool is None:
            await self.start()
        try:
            ctx = self._pool.acquire()
            conn = await ctx.__aenter__()
        except CONNECT_ERRORS as exc:
            raise DatabaseUnavailableError(type(exc).__name__) from None
        try:
            yield conn
        except BaseException as exc:
            await ctx.__aexit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            await ctx.__aexit__(None, None, None)

    @asynccontextmanager
    async def lifespan(self, _app: object) -> AsyncIterator[None]:
        """FastAPI lifespan: open the pool at startup, close it at shutdown."""
        try:
            await self.start()
        except DatabaseUnavailableError as exc:
            logger.warning("database unavailable at startup (%s); will retry lazily", exc)
        try:
            yield
        finally:
            await self.close()


_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class DirectConnectionProvider:
    """One connection per request, straight to PostgreSQL.

    TLS with certificate and host name verification is enforced for every non-loopback host,
    whatever ``sslmode`` the DSN carries: the traffic crosses the public internet.
    """

    def __init__(
        self,
        dsn: str,
        *,
        connect: Connector | None = None,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
    ) -> None:
        host = urlsplit(dsn).hostname
        if not host:
            raise ValueError("database dsn must be a URL with a host")
        self._dsn = dsn
        self._connect = connect or _connect
        self._timeout = connect_timeout
        self._ssl: ssl.SSLContext | bool = (
            False if host in _LOOPBACK_HOSTS else ssl.create_default_context()
        )

    def __repr__(self) -> str:  # never include the DSN
        return "DirectConnectionProvider()"

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        try:
            conn = await self._connect(dsn=self._dsn, ssl=self._ssl, timeout=self._timeout)
        except CONNECT_ERRORS as exc:
            raise DatabaseUnavailableError(type(exc).__name__) from None
        try:
            yield conn
        finally:
            await conn.close()


class HyperdriveConnectionProvider:
    """One connection per request to a Hyperdrive binding (``env.HYPERDRIVE``).

    ``ssl=False`` is correct only for the Workers-internal hop to the Hyperdrive proxy;
    Hyperdrive itself uses TLS to the origin (ADR-0003). Never reuse this provider's
    connections across requests.
    """

    def __init__(
        self,
        binding: Any,
        *,
        connect: Connector | None = None,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
        statement_cache_size: int | None = None,
    ) -> None:
        self._binding = binding
        self._connect = connect or _connect
        self._timeout = connect_timeout
        # Escape hatch if Hyperdrive's transaction pooling rejects named prepared statements
        # (pending validation in real Cloudflare); None keeps asyncpg's default.
        self._statement_cache_size = statement_cache_size

    def __repr__(self) -> str:  # never include credentials
        return "HyperdriveConnectionProvider()"

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        b = self._binding
        options: dict[str, Any] = {
            "host": b.host,
            "port": int(b.port),
            "user": b.user,
            "password": b.password,
            "database": b.database,
            "ssl": False,
            "timeout": self._timeout,
        }
        if self._statement_cache_size is not None:
            options["statement_cache_size"] = self._statement_cache_size
        try:
            conn = await self._connect(**options)
        except CONNECT_ERRORS as exc:
            raise DatabaseUnavailableError(type(exc).__name__) from None
        try:
            yield conn
        finally:
            await conn.close()
