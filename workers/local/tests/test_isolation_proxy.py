import asyncio

import pytest

from ponki_worker.isolation.proxy import MAX_HEAD_BYTES, AllowlistProxy, is_public

HOST = "api.example.com"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.169.254", "100.64.0.1",
        "0.0.0.1", "224.0.0.1", "::1", "fe80::1", "fd00::1", "::ffff:192.168.1.1", "junk",
    ],
)  # fmt: skip
def test_private_addresses_are_refused(address):
    assert not is_public(address)


def test_public_addresses_are_accepted():
    assert is_public("1.1.1.1")
    assert is_public("2606:4700:4700::1111")


@pytest.mark.parametrize("host", ["*.example.com", "EXAMPLE.com", "1.1.1.1", "localhost", "a b.c"])
def test_allowlist_takes_exact_names_only(host):
    with pytest.raises(ValueError, match="exact"):
        AllowlistProxy({host})


async def ask(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    try:
        return await asyncio.wait_for(reader.read(200), 5)
    except ConnectionResetError:
        return b""
    finally:
        writer.close()


def make_proxy(addresses, dialed, port=0):
    async def resolver(host, _port):
        return addresses

    async def dialer(address, _port):
        dialed.append(address)
        return await asyncio.open_connection("127.0.0.1", port)

    return AllowlistProxy({HOST}, resolver=resolver, dialer=dialer)


@pytest.mark.parametrize(
    ("request_", "status"),
    [
        (b"CONNECT evil.com:443 HTTP/1.1\r\n\r\n", b"403"),
        (b"CONNECT x.api.example.com:443 HTTP/1.1\r\n\r\n", b"403"),
        (b"CONNECT api.example.com:22 HTTP/1.1\r\n\r\n", b"403"),
        (b"CONNECT 192.168.1.1:443 HTTP/1.1\r\n\r\n", b"403"),
        (b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n", b"405"),
        (b"GET http://api.example.com/ HTTP/1.1\r\n\r\n", b"405"),
        (b"A" * (MAX_HEAD_BYTES * 2) + b"\r\n\r\n", b""),
    ],
)
async def test_everything_else_is_denied_without_dialing(request_, status):
    dialed = []
    async with make_proxy(["1.1.1.1"], dialed) as proxy:
        assert status in (await ask(proxy.port, request_))[:20]
    assert dialed == []


@pytest.mark.parametrize("addresses", [["192.168.1.1"], ["1.1.1.1", "127.0.0.1"], []])
async def test_allowed_name_resolving_to_private_address_is_refused(addresses):
    dialed = []
    async with make_proxy(addresses, dialed) as proxy:
        reply = await ask(proxy.port, f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
    assert b" 502 " in reply
    assert dialed == []


async def test_tunnels_both_ways_to_the_vetted_address():
    async def echo(reader, writer):
        writer.write(b"got:" + await reader.read(100))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(echo, "127.0.0.1", 0)
    dialed = []
    async with (
        server,
        make_proxy(["1.1.1.1"], dialed, server.sockets[0].getsockname()[1]) as proxy,
    ):
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
        writer.write(f"CONNECT {HOST.upper()}:443 HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        assert b" 200 " in await reader.readuntil(b"\r\n\r\n")
        writer.write(b"hello")
        writer.write_eof()
        assert await asyncio.wait_for(reader.read(), 5) == b"got:hello"
        writer.close()
    assert dialed == ["1.1.1.1"]


async def test_exit_closes_open_tunnels():
    async def hold(reader, writer):
        await reader.read()
        writer.close()

    server = await asyncio.start_server(hold, "127.0.0.1", 0)
    async with server:
        proxy = make_proxy(["1.1.1.1"], [], server.sockets[0].getsockname()[1])
        async with asyncio.timeout(5):
            async with proxy:
                reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port)
                writer.write(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
                await reader.readuntil(b"\r\n\r\n")
            assert await reader.read() == b""
        writer.close()
