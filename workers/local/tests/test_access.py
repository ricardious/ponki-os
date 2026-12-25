"""Dashboard sign-in from the bot and this PC (ADR-0029)."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from ponki_contracts.sessions import LoginCodeResponse
from ponki_worker.access import DashboardAccess, PairingStore, dashboard_url, login_link
from ponki_worker.dashboard import DashboardBridgeServer
from ponki_worker.errors import ConfigurationError, PonkiError

URL = "https://dash.test"
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


def make_access(error: Exception | None = None) -> DashboardAccess:
    async def create_code():
        if error:
            raise error
        return LoginCodeResponse(code="ABCDE01234", expires_at=NOW)

    async def revoke_all():
        return 2

    return DashboardAccess(create_code, revoke_all, URL)


async def test_bot_command_offers_button_and_typed_code():
    reply = await make_access().handle("entrar", html=True)
    assert "<code>ABCDE-01234</code>" in reply.text
    (button,) = reply.reply_markup["inline_keyboard"][0]
    assert button["url"] == f"{URL}/#login=ABCDE01234"


async def test_bot_closes_sessions_and_reports_api_errors():
    assert "2" in (await make_access().handle("cerrarsesiones", html=True)).text
    failed = await make_access(PonkiError("<down>")).handle("entrar", html=True)
    assert "&lt;down&gt;" in failed.text
    assert failed.reply_markup is None


def test_dashboard_url_must_be_an_origin(monkeypatch):
    monkeypatch.setenv("PONKI_DASHBOARD_URL", "https://dash.test/")
    assert dashboard_url() == URL
    monkeypatch.setenv("PONKI_DASHBOARD_URL", "http://evil.test")
    with pytest.raises(ConfigurationError):
        dashboard_url()


def test_pairing_secret_is_private_single_use_and_expires(tmp_path):
    store = PairingStore(tmp_path)
    secret = store.create(NOW)
    assert store.path.stat().st_mode & 0o077 == 0
    assert secret not in store.path.read_text()
    assert not store.consume("otro", NOW)
    assert store.consume(secret, NOW)
    assert not store.consume(secret, NOW)
    assert not store.consume(store.create(NOW), NOW + timedelta(minutes=5))
    assert login_link(URL, "C", pair="P") == f"{URL}/#login=C&pair=P"


async def test_bridge_pairs_only_listed_origins_with_the_secret(tmp_path):
    store = PairingStore(tmp_path)
    server = DashboardBridgeServer(
        data=None, token="t" * 40, port=8766, allowed_origins=(URL,), pair=store.consume
    )

    async def pair(body: object, origin: str | None = URL) -> tuple[int, bytes]:
        headers = {"host": "127.0.0.1:8766"} | ({"origin": origin} if origin else {})
        status, _, out = await server.handle_request(
            "POST", "/local/pair", headers, json.dumps(body).encode()
        )
        return status, out

    secret = store.create()
    assert (await pair({"secret": secret}, "https://evil.test"))[0] == 403
    assert (await pair({"secret": secret}, None))[0] == 401
    for bad in ({}, [], {"secret": 1}, {"secret": "x"}):
        assert (await pair(bad))[0] == 401
    status, out = await pair({"secret": secret})
    assert status == 200
    assert json.loads(out) == {"token": "t" * 40}
    assert (await pair({"secret": secret}))[0] == 401
