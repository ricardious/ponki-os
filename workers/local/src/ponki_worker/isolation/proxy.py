"""Loopback HTTP CONNECT proxy that only tunnels to an exact host allowlist on port 443.

It is the sandbox's single way out. Names are resolved here and only globally routable
addresses are dialled, so an allowed name pointing at the LAN is refused. TLS is end to end:
the proxy sees host names, never contents (so it cannot detect domain fronting).
"""

import asyncio
import contextlib
import logging
import re
import socket
from collections.abc import Awaitable, Callable, Iterable
from ipaddress import ip_address
from typing import Self

from ponki_worker.logs import log_event

logger = logging.getLogger(__name__)

HTTPS_PORT = 443
MAX_HEAD_BYTES = 16 * 1024
MAX_CONNECTIONS = 64
HEAD_TIMEOUT = 10.0
CONNECT_TIMEOUT = 10.0
_CHUNK = 64 * 1024
_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$")
_CONNECT = re.compile(rb"^CONNECT ([A-Za-z0-9.-]{1,253}):(\d{1,5}) HTTP/1\.[01]\r\n")

Resolver = Callable[[str, int], Awaitable[list[str]]]
Connection = tuple[asyncio.StreamReader, asyncio.StreamWriter]
Dialer = Callable[[str, int], Awaitable[Connection]]


async def resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def is_public(address: str) -> bool:
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    ip = mapped or ip
    return ip.is_global and not ip.is_multicast


class AllowlistProxy:
    """``async with AllowlistProxy({"api.example.com"}) as proxy: proxy.port``."""

    def __init__(
        self,
        allowed_hosts: Iterable[str],
        *,
        resolver: Resolver = resolve,
        dialer: Dialer = asyncio.open_connection,
    ) -> None:
        self._allowed = frozenset(allowed_hosts)
        for host in self._allowed:
            if not _HOST.match(host) or host.rsplit(".", 1)[1].isdigit():
                raise ValueError(f"not an exact lowercase host name: {host!r}")
        self._resolve = resolver
        self._dial = dialer
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self.port = 0

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(
            self._accept, "127.0.0.1", 0, limit=MAX_HEAD_BYTES
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        assert self._server is not None  # noqa: S101 - set by __aenter__
        self._server.close()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._server.abort_clients()  # a peer that stopped reading must not block shutdown
        await self._server.wait_closed()

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if len(self._tasks) >= MAX_CONNECTIONS:
            writer.close()
            return
        task = asyncio.create_task(self._serve(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream: asyncio.StreamWriter | None = None
        try:
            try:
                async with asyncio.timeout(HEAD_TIMEOUT):
                    head = await reader.readuntil(b"\r\n\r\n")
            except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                return
            match = _CONNECT.match(head)
            if match is None:
                await self._reply(writer, "405 Method Not Allowed")
                return
            host, port = match[1].decode().lower(), int(match[2])
            if port != HTTPS_PORT or host not in self._allowed:
                log_event(logger, logging.WARNING, "proxy.denied", host=host, port=port)
                await self._reply(writer, "403 Forbidden")
                return
            connection = await self._open(host, port)
            if connection is None:
                await self._reply(writer, "502 Bad Gateway")
                return
            up_reader, upstream = connection
            await self._reply(writer, "200 Connection Established")
            async with asyncio.TaskGroup() as group:
                group.create_task(_pipe(reader, upstream))
                group.create_task(_pipe(up_reader, writer))
        except (OSError, ExceptionGroup):
            pass  # either side went away; nothing to recover
        finally:
            # No await between closes: a cancellation here must not leave one side open.
            writer.close()
            if upstream is not None:
                upstream.close()

    async def _open(self, host: str, port: int) -> Connection | None:
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                addresses = await self._resolve(host, port)
                if not addresses or not all(is_public(a) for a in addresses):
                    log_event(logger, logging.WARNING, "proxy.non_public_address", host=host)
                    return None
                for address in addresses:
                    with contextlib.suppress(OSError):
                        return await self._dial(address, port)
        except (OSError, TimeoutError):
            pass
        log_event(logger, logging.WARNING, "proxy.upstream_unreachable", host=host)
        return None

    @staticmethod
    async def _reply(writer: asyncio.StreamWriter, status: str) -> None:
        writer.write(f"HTTP/1.1 {status}\r\n\r\n".encode())
        await writer.drain()


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(_CHUNK):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()
