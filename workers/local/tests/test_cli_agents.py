import hashlib

import pytest
from rich.console import Console
from typer.testing import CliRunner

from ponki_contracts.jobs import result_digest
from ponki_worker import cli
from ponki_worker.credentials import CredentialStore


@pytest.fixture
def invoke(api, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))

    def run(*args, stdin=None):
        state = cli.CliState(
            transport=api.transport(),
            store=CredentialStore(tmp_path / "config"),
            data_dir=tmp_path / "data",
        )
        env = {"PONKI_ADMIN_TOKEN": api.admin_token}
        argv = ["--api-url", api.url, *args]
        return CliRunner().invoke(cli.app, argv, obj=state, env=env, input=stdin)

    return run


@pytest.fixture
def waiting(api, tmp_path):
    job_id = api.add_job("agent_codex", {"prompt": "p"})
    job = api.jobs[job_id]
    job.status = "WAITING_APPROVAL"
    job.result = {
        "summary": "[red]hola[/red] \x1b[2J",
        "duration_ms": 1,
        "usage": None,
        "artifacts": [
            {
                "name": "out.md",
                "media_type": "text/markdown",
                "size_bytes": 4,
                "sha256": hashlib.sha256(b"hola").hexdigest(),
            }
        ],
    }
    stored = tmp_path / "data" / "artifacts" / str(job_id) / "out.md"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"hola")
    return job


def test_agent_run_defaults_to_read_only_with_approval(api, invoke):
    result = invoke("agent", "run", "codex", "-p", "-", stdin="resume esto")
    assert result.exit_code == 0, result.output
    (job,) = api.jobs.values()
    assert (job.type, job.payload["prompt"]) == ("agent_codex", "resume esto")
    assert (job.payload["mode"], job.payload["requires_approval"]) == ("read_only", True)


def test_approve_shows_untrusted_text_verbatim_and_binds_the_version(api, invoke, waiting):
    result = invoke("jobs", "approve", str(waiting.id), stdin="y\n")
    assert result.exit_code == 0, result.output
    assert "[red]hola[/red]" in result.output
    assert "\x1b" not in result.output
    assert "MISSING" not in result.output
    sent = api.calls_to("job_approve")[0].body
    assert sent["subject_sha256"] == result_digest(waiting.result)
    assert waiting.status == "COMPLETED"


def test_decision_needs_confirmation(api, invoke, waiting):
    assert invoke("jobs", "approve", str(waiting.id), stdin="n\n").exit_code == 1
    assert waiting.status == "WAITING_APPROVAL"
    assert invoke("jobs", "reject", str(waiting.id), stdin="y\n").exit_code == 0
    assert waiting.status == "REJECTED"
    assert invoke("jobs", "approve", str(waiting.id), stdin="y\n").exit_code == 1


def test_changed_local_file_is_flagged(invoke, waiting, tmp_path):
    (tmp_path / "data" / "artifacts" / str(waiting.id) / "out.md").write_text("otra")
    assert "MISSING OR CHANGED" in invoke("jobs", "artifacts", str(waiting.id)).output


def test_jobs_cancel(invoke, waiting):
    assert "CANCELLED" in invoke("jobs", "cancel", str(waiting.id)).output


@pytest.mark.parametrize("host", ["*.example.com", "192.168.1.1", "localhost"])
def test_configure_opencode_rejects_loose_hosts(invoke, host):
    args = ("agent", "configure-opencode", "--model", "p/m", "--host")
    assert invoke(*args, host).exit_code == 1
    assert invoke(*args, "api.example.com").exit_code == 0
    assert invoke(*args, "api.example.com", "--variant", "low").exit_code == 0
    assert invoke(*args, "api.example.com", "--variant", "LOW!").exit_code == 1


def test_agent_status_reports_missing_sessions(invoke):
    output = invoke("agent", "status").output
    assert "codex: " in output
    assert "ready" not in output


@pytest.mark.parametrize("unified", [False, True])
def test_antigravity_login_selects_primary_without_inheriting_credentials(
    invoke, monkeypatch, tmp_path, unified
):
    from types import SimpleNamespace

    from ponki_worker.agents import AntigravityAdapter

    home = tmp_path / "config" / "agents" / "antigravity"
    monkeypatch.setattr(AntigravityAdapter, "binary", staticmethod(lambda: tmp_path / "agy"))

    def fake_login(argv, *, env, cwd, **kwargs):
        assert argv[1:] == ["login", "--no-browser"]
        assert env["HOME"] == str(home)
        assert cwd == str(home)
        assert "PONKI_ADMIN_TOKEN" not in env
        token = home / ".gemini/antigravity-cli/antigravity-oauth-token"
        if unified:
            (home / ".gemini/antigravity-unified-session").touch()
            token = token.with_name(token.name + "-unified")
        token.write_text("fake")
        return SimpleNamespace(returncode=0)

    async def ready(paths):
        return {"antigravity": None, "opencode": None}

    monkeypatch.setattr(cli, "agent_problems", ready)
    monkeypatch.setattr(cli.subprocess, "run", fake_login)
    result = invoke("agent", "login", "antigravity")
    assert result.exit_code == 0, result.output
    assert (home.parent / "primary").read_text() == "antigravity"
    assert invoke("agent", "antigravity", "select", "--model", "test-model").exit_code == 0
    assert invoke("agent", "antigravity", "select", "--model", "--auto").exit_code != 0
    assert (home / "model").read_text() == "test-model"
    assert invoke("agent", "primary", "opencode").exit_code == 0
    assert (home.parent / "primary").read_text() == "opencode"


def test_interactive_chat_preferences(invoke, monkeypatch, tmp_path):
    from ponki_worker.agents import CodexAdapter
    from ponki_worker.agents.menu import ChatMenu

    monkeypatch.setattr(CodexAdapter, "problem", lambda self: None)
    result = invoke("agent", "menu", stdin="1\n3\n2\ntest-1\n3\n4\n4\n0\n")
    assert result.exit_code == 0, result.output
    assert "Preguntas del bot hoy" in result.output
    saved = ChatMenu(cli.AgentPaths(tmp_path / "config", tmp_path / "data")).load()
    assert (saved.agent, saved.model, saved.effort) == ("codex", "test-1", "high")
