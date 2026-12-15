"""An authorized lab connection may reference a local academic session."""

import json
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic.autosubmit import AutoSubmitConfig
from ponki_worker.academic.session import AcademicSession, SessionStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError
from ponki_worker.integrations.moodle.client import MoodleClient
from ponki_worker.integrations.moodle.connections import MoodleConnectionManager
from ponki_worker.integrations.moodle.errors import MoodleManualAuthRequiredError, MoodleTargetError
from ponki_worker.integrations.moodle.session import MoodleLabTarget, MoodleTargetStore
from ponki_worker.quizzes.autoquiz import resolve_quiz_target

SITE = "https://lab.example.org/campus"


def login(directory, user=123, site=SITE, key="a"):
    session = AcademicSession(site=site, user_id=user, token=SecretStr(key * 32))
    SessionStore(directory).save(session)
    return session


def test_link_once_and_renew(tmp_path):
    state = cli.CliState(store=CredentialStore(tmp_path))
    args = ["quiz", "connections", "link-academic"]
    runner = CliRunner()
    assert runner.invoke(cli.app, args, obj=state).exit_code != 0
    first = login(tmp_path)
    store = MoodleTargetStore(tmp_path)
    for _ in range(2):
        result = runner.invoke(cli.app, args, obj=state)
        assert result.exit_code == 0, result.output
        assert first.token.get_secret_value() not in result.output
    assert store.require_authorized("academic").rest_token == first.token
    store.set_default("academic")
    store.update_cookies("academic", {"MoodleSession": "fake"})
    saved = json.loads(store.path.read_text())["academic"]
    assert saved["rest_token"] is None
    assert saved["cookies"] == {}
    assert first.token.get_secret_value() not in store.path.read_text()
    new = login(tmp_path, key="b")
    assert store.require_authorized("academic").rest_token == new.token
    SessionStore(tmp_path).delete()
    with pytest.raises(ConfigurationError):
        store.require_authorized("academic")


@pytest.mark.parametrize(
    ("user", "site"), [(124, SITE), (123, SITE + "2"), (123, "https://lab.example.org:8443/campus")]
)
def test_account_and_site_are_pinned(tmp_path, user, site):
    login(tmp_path)
    store = MoodleTargetStore(tmp_path)
    store.save(store.academic_target("academic"))
    login(tmp_path, user, site)
    with pytest.raises(MoodleTargetError):
        store.require_authorized("academic")
    with pytest.raises(MoodleTargetError):
        store.save(store.academic_target("academic"))
    assert resolve_quiz_target(store, AutoSubmitConfig(), site_url=site, user_id=user) is None


def test_existing_connections_are_preserved(tmp_path):
    login(tmp_path)
    store = MoodleTargetStore(tmp_path)
    old = MoodleLabTarget(slug="lab", label="Lab", base_url=SITE, is_default=True)
    store.save(old)
    with pytest.raises(MoodleTargetError):
        store.academic_target("lab")
    store.save(store.academic_target("academic"))
    assert store.get("lab") == old
    assert resolve_quiz_target(store, AutoSubmitConfig(), site_url=SITE, user_id=123) == old
    assert (
        resolve_quiz_target(
            store, AutoSubmitConfig(quiz_target="academic"), site_url=SITE, user_id=123
        ).slug
        == "academic"
    )


@pytest.mark.parametrize("reply", ["same", "different", "redirect"])
async def test_probe_checks_identity_and_never_forwards_token(tmp_path, reply, monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *_args: [])
    session = login(tmp_path)
    manager = MoodleConnectionManager(tmp_path)
    manager.store.save(manager.store.academic_target("academic"))
    requests = []

    def handle(request):
        requests.append(request)
        assert str(request.url) == SITE + "/webservice/rest/server.php"
        data = parse_qs(request.content.decode())
        assert data["wstoken"] == [session.token.get_secret_value()]
        assert data["wsfunction"] == ["core_webservice_get_site_info"]
        if reply == "redirect":
            return httpx.Response(307, headers={"Location": "/other"})
        return httpx.Response(200, json={"userid": 123 if reply == "same" else 456})

    result = await manager.probe_connection("academic", http_transport=httpx.MockTransport(handle))
    assert (result.status.value == "connected") == (reply == "same")
    assert len(requests) == 1
    assert session.token.get_secret_value() not in manager.store.path.read_text()
    with pytest.raises(MoodleManualAuthRequiredError):
        await MoodleClient(manager.store.require_authorized("academic")).connect()


@pytest.mark.parametrize("collision", [True, False])
def test_sync_only_sends_metadata(tmp_path, api, collision):
    session = login(tmp_path)
    store = CredentialStore(tmp_path)
    store.save(api.credentials())
    calls = []

    def respond(request):
        if request.method == "GET":
            remote = {
                "slug": "academic",
                "label": "Moodle académico",
                "enabled": True,
                "worker_id": None,
                "base_url": SITE,
                "auth_mode": "api_token",
                "allowed_hosts": [],
                "id": str(api.worker_id),
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }
            return httpx.Response(200, json={"items": [remote] if collision else []})
        payload = json.loads(request.content)
        calls.append(payload)
        assert session.token.get_secret_value() not in request.content.decode()
        assert "academic_user_id" not in payload
        assert payload["worker_id"] == str(api.worker_id)
        assert payload["base_url"] == SITE
        assert payload["auth_mode"] == "api_token"
        return httpx.Response(
            201,
            json={
                **payload,
                "id": str(api.worker_id),
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            },
        )

    result = CliRunner().invoke(
        cli.app,
        ["quiz", "connections", "link-academic", "--sync-api"],
        obj=cli.CliState(store=store, transport=httpx.MockTransport(respond)),
        env={"PONKI_ADMIN_TOKEN": api.admin_token},
    )
    if collision:
        assert result.exit_code != 0
        assert "--slug" in result.output
        assert not calls
        assert not MoodleTargetStore(tmp_path).path.exists()
        return
    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert session.token.get_secret_value() not in result.output
    assert api.admin_token not in result.output
