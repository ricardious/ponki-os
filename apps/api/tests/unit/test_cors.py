"""Explicit allowlist CORS middleware and settings validation (ADR-0025)."""

import pytest

from ponki_api.middleware import AllowlistCorsMiddleware
from ponki_api.settings import parse_cors_origins


def test_parse_cors_origins_accepts_https_and_loopback_and_rejects_wildcards():
    assert parse_cors_origins("") == ()
    assert parse_cors_origins(None) == ()
    assert parse_cors_origins(
        "https://ponki-dashboard.vercel.app/, http://127.0.0.1:5173, https://ponki-dashboard.vercel.app"
    ) == ("https://ponki-dashboard.vercel.app", "http://127.0.0.1:5173")

    for bad in ("*", "https://*", "http://example.com", "https://a.test/path", "javascript:x"):
        with pytest.raises(ValueError, match="invalid CORS origin"):
            parse_cors_origins(bad)


async def _call_asgi(
    middleware: AllowlistCorsMiddleware, method: str, headers: dict[str, str]
) -> tuple[int, dict[str, str]]:
    sent: list[dict] = []
    scope = {
        "type": "http",
        "method": method,
        "path": "/api/v1/status",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await middleware(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    out_headers = {k.decode().lower(): v.decode() for k, v in start.get("headers", [])}
    return start["status"], out_headers


async def test_cors_middleware_emits_headers_only_for_allowed_origins():
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    allowed = "https://ponki-dashboard.vercel.app"
    mw = AllowlistCorsMiddleware(inner, allowed_origins=(allowed,))

    # Preflight for allowed origin -> 204 with exact ACAO
    status, headers = await _call_asgi(
        mw,
        "OPTIONS",
        {"Origin": allowed, "Access-Control-Request-Method": "POST"},
    )
    assert status == 204
    assert headers["access-control-allow-origin"] == allowed
    assert "Authorization" in headers["access-control-allow-headers"]
    assert headers["vary"] == "Origin"

    # Normal GET for allowed origin -> adds ACAO and exposes X-Request-ID
    status, headers = await _call_asgi(mw, "GET", {"Origin": allowed})
    assert status == 200
    assert headers["access-control-allow-origin"] == allowed
    assert headers["access-control-expose-headers"] == "X-Request-ID"

    # Unlisted origin -> passes through with zero CORS headers
    status, headers = await _call_asgi(mw, "GET", {"Origin": "https://evil.test"})
    assert status == 200
    assert "access-control-allow-origin" not in headers
