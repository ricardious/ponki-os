import json
import stat
import sys
from uuid import UUID

import pytest
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.credentials import CredentialStore

runner = CliRunner()


@pytest.fixture(autouse=True)
def wide_console(monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    monkeypatch.delenv("PONKI_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("PONKI_API_URL", raising=False)
    monkeypatch.delenv("PONKI_ALLOW_INSECURE_HTTP", raising=False)


@pytest.fixture
def store(tmp_path) -> CredentialStore:
    return CredentialStore(tmp_path / "ponki")


def invoke(api, store, args, *, admin=True, env=None):
    state = cli.CliState(transport=api.transport(), store=store)
    full_env = {"PONKI_ADMIN_TOKEN": api.admin_token} if admin else {}
    full_env.update(env or {})
    return runner.invoke(cli.app, ["--api-url", api.url, *args], obj=state, env=full_env)


def register(api, store):
    result = invoke(api, store, ["worker", "register", "--name", "laptop"])
    assert result.exit_code == 0, result.output
    return result


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_worker_register_stores_token_securely(api, store):
    result = register(api, store)
    assert "Registered worker" in result.output
    assert api.worker_token not in result.output
    assert api.admin_token not in result.output
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    creds = store.load()
    assert creds.worker_id == api.worker_id
    assert creds.api_url == api.url
    assert [c.value for c in creds.capabilities] == ["echo"]
    reg = api.calls_to("worker_register")[0]
    assert reg.headers["Authorization"] == f"Bearer {api.admin_token}"
    assert reg.body["capabilities"] == ["echo"]


def test_worker_register_refuses_to_overwrite(api, store):
    register(api, store)
    result = invoke(api, store, ["worker", "register", "--name", "other"])
    assert result.exit_code == 1
    assert "--force" in result.output


def test_admin_token_required_when_not_interactive(api, store):
    result = invoke(api, store, ["jobs", "list"], admin=False)
    assert result.exit_code == 1
    assert "PONKI_ADMIN_TOKEN" in result.output
    assert api.calls == []


def test_malformed_admin_token_rejected(api, store):
    result = invoke(api, store, ["jobs", "list"], admin=False, env={"PONKI_ADMIN_TOKEN": "nope"})
    assert result.exit_code == 1
    assert "malformed" in result.output


def test_plain_http_remote_api_rejected(api, store):
    state = cli.CliState(transport=api.transport(), store=store)
    result = runner.invoke(
        cli.app, ["--api-url", "http://api.example.com", "status"], obj=state, env={}
    )
    assert result.exit_code == 1
    assert "HTTPS" in result.output


def test_jobs_create_show_list(api, store):
    created = invoke(api, store, ["jobs", "create", "-m", "hola", "--json"])
    assert created.exit_code == 0, created.output
    job = json.loads(created.output)
    assert job["payload"] == {"message": "hola"}
    assert job["status"] == "QUEUED"

    shown = invoke(api, store, ["jobs", "show", job["id"]])
    assert shown.exit_code == 0, shown.output
    assert "QUEUED" in shown.output
    assert "hola" in shown.output

    listed = invoke(api, store, ["jobs", "list", "--status", "QUEUED", "--json"])
    assert listed.exit_code == 0, listed.output
    assert [j["id"] for j in json.loads(listed.output)["items"]] == [job["id"]]
    assert api.calls_to("job_list")[0].url.params["status"] == "QUEUED"


def test_jobs_create_validates_locally(api, store):
    result = invoke(api, store, ["jobs", "create", "-m", "x" * 5000])
    assert result.exit_code == 1
    assert api.calls_to("job_create") == []


def test_jobs_show_not_found_reports_api_error(api, store):
    result = invoke(api, store, ["jobs", "show", "00000000-0000-0000-0000-000000000001"])
    assert result.exit_code == 1
    assert "NOT_FOUND" in result.output
    assert "req-fake" in result.output


def test_status_without_admin_token(api, store):
    result = invoke(api, store, ["status"], admin=False)
    assert result.exit_code == 0, result.output
    assert "API reachable" in result.output
    assert "not registered" in result.output
    assert [c.route for c in api.calls] == ["health"]


def test_status_with_admin_token(api, store):
    api.add_job()
    register(api, store)
    result = invoke(api, store, ["status"])
    assert result.exit_code == 0, result.output
    assert "Server status" in result.output
    assert "Jobs QUEUED" in result.output
    assert "laptop" in result.output


def test_status_api_unreachable(api, store):
    import httpx

    api.fail_next("health", exc=httpx.ConnectError)
    result = invoke(api, store, ["status"], admin=False)
    assert result.exit_code == 1
    assert "unreachable" in result.output


def test_worker_start_processes_echo_and_worker_status(api, store):
    register(api, store)
    created = json.loads(invoke(api, store, ["jobs", "create", "-m", "ping", "--json"]).output)
    result = invoke(
        api,
        store,
        ["worker", "start", "--max-jobs", "1", "--poll-min", "0.1", "--poll-max", "0.1"],
        admin=False,
    )
    assert result.exit_code == 0, result.output
    assert api.worker_token not in result.output
    job = api.jobs[UUID(created["id"])]
    assert job.status == "COMPLETED"
    assert job.result == {"message": "ping"}

    status = invoke(api, store, ["worker", "status"])
    assert status.exit_code == 0, status.output
    assert "online" in status.output


def test_worker_start_without_registration(api, store):
    result = invoke(api, store, ["worker", "start", "--max-jobs", "1"], admin=False)
    assert result.exit_code == 1
    assert "not registered" in result.output


def test_worker_token_is_pinned_to_issuing_api(api, store):
    register(api, store)
    state = cli.CliState(transport=api.transport(), store=store)
    result = runner.invoke(
        cli.app,
        ["--api-url", "https://other.example.com", "worker", "start", "--max-jobs", "1"],
        obj=state,
        env={},
    )
    assert result.exit_code == 1
    assert "issued for" in result.output
    assert api.calls_to("worker_heartbeat") == []


@pytest.mark.parametrize(
    ("flags", "env", "expected"),
    [
        ([], {}, "https://api.ponki.test"),
        ([], {"PONKI_API_URL": ""}, "https://api.ponki.test"),
        ([], {"PONKI_API_URL": "https://env.example/"}, "https://env.example"),
        (
            ["--api-url", "http://127.0.0.1:8000"],
            {"PONKI_API_URL": "https://env.example"},
            "http://127.0.0.1:8000",
        ),
    ],
)
def test_fresh_shell_uses_registration_unless_overridden(api, store, flags, env, expected):
    register(api, store)
    before = store.path.read_bytes()
    result = runner.invoke(
        cli.app,
        [*flags, "status"],
        obj=cli.CliState(transport=api.transport()),
        env={"PONKI_CONFIG_DIR": str(store.directory), **env},
    )
    assert result.exit_code == 0, result.output
    assert str(api.calls_to("health")[0].url) == expected + "/health"
    assert f"API reachable at {expected}" in result.output
    assert store.path.read_bytes() == before
    assert api.worker_token not in result.output


def test_status_without_registration_keeps_local_development_default(api, store):
    state = cli.CliState(transport=api.transport(), store=store)
    result = runner.invoke(cli.app, ["status"], obj=state)
    assert result.exit_code == 0, result.output
    assert str(api.calls[0].url) == "http://127.0.0.1:8000/health"


@pytest.mark.parametrize("bad_url", ["", "http://remote.example", "https://name:secret@api.test"])
def test_unsafe_saved_url_does_not_send_requests(api, store, bad_url):
    store.save(api.credentials(api_url=bad_url))
    state = cli.CliState(transport=api.transport(), store=store)
    result = runner.invoke(
        cli.app, ["status"], obj=state, env={"PONKI_ADMIN_TOKEN": api.admin_token}
    )
    assert result.exit_code == 1
    assert api.calls == []
    assert "secret" not in result.output


def test_corrupt_registration_does_not_redirect_or_block_offline_commands(api, store):
    store.save(api.credentials())
    store.path.write_text("{")
    state = cli.CliState(transport=api.transport(), store=store)
    result = runner.invoke(cli.app, ["status"], obj=state)
    assert result.exit_code == 1
    assert "unreadable or invalid" in result.output
    assert api.calls == []
    result = runner.invoke(cli.app, ["worker", "poke"], obj=state)
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("override", [False, True])
def test_doctor_uses_same_api_as_status(api, store, tmp_path, monkeypatch, override):
    store.save(api.credentials())
    flags = ["--api-url", "http://127.0.0.1:8000"] if override else []
    expected = "http://127.0.0.1:8000" if override else api.url

    async def check_only_api(*args, check_api):
        assert await check_api()
        return []

    monkeypatch.setattr(cli, "run_doctor", check_only_api)
    state = cli.CliState(transport=api.transport(), store=store, data_dir=tmp_path / "data")
    result = runner.invoke(cli.app, [*flags, "doctor"], obj=state)
    assert result.exit_code == 0, result.output
    assert str(api.calls[0].url) == expected + "/health"


def test_bot_admin_private_setup(api, store):
    args = ["bot", "configure-admin"]
    path = store.directory / "admin.token"
    assert invoke(api, store, args).exit_code != 0
    assert not path.exists()
    store.directory.mkdir(mode=0o700, exist_ok=True)
    for name, value in [("telegram.token", "fake"), ("telegram.json", '{"chat_id": 1}')]:
        file = store.directory / name
        file.write_text(value)
        file.chmod(0o600)
    assert invoke(api, store, [*args, "--check"]).exit_code != 0
    invalid = "pkw_" + "x" * 43
    result = invoke(api, store, args, env={"PONKI_ADMIN_TOKEN": invalid})
    assert result.exit_code != 0
    assert invalid not in result.output
    assert not path.exists()
    result = invoke(api, store, args)
    assert result.exit_code == 0, result.output
    assert api.admin_token not in result.output
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert invoke(api, store, [*args, "--check"], admin=False).exit_code == 0
    assert invoke(api, store, args, env={"PONKI_ADMIN_TOKEN": "pka_" + "b" * 43}).exit_code == 0
    assert path.read_text().strip() == api.admin_token
    path.chmod(0o644)
    assert invoke(api, store, [*args, "--check"]).exit_code != 0
    path.unlink()
    target = store.directory / "other"
    path.symlink_to(target)
    assert invoke(api, store, args).exit_code != 0
    assert not target.exists()
