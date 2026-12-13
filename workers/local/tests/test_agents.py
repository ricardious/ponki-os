"""Adapters and runner. CLIs are simulated: no test here can reach a model."""

import asyncio
import json
from dataclasses import replace
from uuid import uuid4

import pytest

from ponki_contracts.jobs import AgentRunPayload, ArtifactInfo, Capability, JobType
from ponki_worker.agents import (
    AgentPaths,
    AgentRunner,
    CodexAdapter,
    OpenCodeAdapter,
    base,
    codex,
    opencode,
    registry,
)
from ponki_worker.agents.base import AgentOutput, build_result, clean_text
from ponki_worker.handlers import HandlerFailedError, JobContext
from ponki_worker.isolation import IsolationUnavailableError, Mount, SandboxResult, SandboxSpec
from ponki_worker.isolation.sandbox import check_isolation, run_sandboxed

SECRET = "refresh-token-value-0123456789"
AUTH = json.dumps({"tokens": {"refresh_token": SECRET}}).encode()


def lines(*events) -> bytes:
    return b"\n".join(e if isinstance(e, bytes) else json.dumps(e).encode() for e in events)


def message(text):
    return {"type": "item.completed", "item": {"id": "i", "type": "agent_message", "text": text}}


DONE = {"type": "turn.completed", "usage": {"input_tokens": 22, "output_tokens": 10}}


@pytest.fixture
def paths(tmp_path) -> AgentPaths:
    return AgentPaths(tmp_path / "config", tmp_path / "data")


@pytest.fixture
def adapter(paths, monkeypatch, tmp_path) -> CodexAdapter:
    binary = tmp_path / "pkg" / "bin" / "codex"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"\x7fELF")
    monkeypatch.setattr(codex, "native_binary", lambda: binary)
    found = CodexAdapter(paths)
    found.auth_file.parent.mkdir(parents=True)
    found.auth_file.write_bytes(AUTH)
    return found


def payload(**kw) -> AgentRunPayload:
    return AgentRunPayload(prompt="private prompt", **kw)


def ctx() -> JobContext:
    return JobContext(job_id=uuid4(), attempt=1, cancel_event=asyncio.Event())


# ---------------------------------------------------------------- parsing


def test_codex_takes_last_message_of_a_completed_turn(paths):
    parse = CodexAdapter(paths).parse
    out = parse(
        lines(b'cut "line', message("a"), {"type": "error", "message": "x"}, message("b"), DONE)
    )
    assert out is not None
    assert (out.summary, out.usage.input_tokens, out.usage.output_tokens) == ("b", 22, 10)
    assert parse(lines(message("partial"))) is None
    assert parse(lines(message("a"), {"type": "turn.failed", "error": {}})) is None
    assert parse(lines(DONE)) is None
    assert parse(lines(["x"], 3, {"type": "item.completed", "item": 4}, {"type": "x"})) is None


def oc(kind, **part):
    return {"type": kind, "part": part}


def test_opencode_takes_last_step_and_adds_tokens(paths):
    parse = OpenCodeAdapter(paths).parse
    tokens = {"input": 4, "output": 5, "cache": {"read": 6, "write": 1}}
    steps = [
        oc("step_start"),
        oc("text", text="voy a escribir"),
        oc("step_finish", reason="tool-calls", tokens=tokens),
        oc("step_start"),
        oc("text", text="Hola final"),
    ]
    out = parse(lines(*steps, oc("step_finish", reason="stop", tokens=tokens)))
    assert out is not None
    assert (out.summary, out.usage.input_tokens, out.usage.output_tokens) == ("Hola final", 22, 10)
    assert parse(lines(*steps)) is None
    cut = parse(lines(*steps, oc("step_finish", reason="length", tokens=tokens)))
    assert cut is not None
    assert not cut.complete
    assert parse(lines({"type": "error", "error": {"name": "UnknownError"}})) is None


# ---------------------------------------------------------------- commands


@pytest.mark.parametrize(
    ("mode", "sandbox"), [("read_only", "read-only"), ("workspace_write", "workspace-write")]
)
def test_codex_command_is_restricted_and_hides_the_prompt(adapter, tmp_path, mode, sandbox):
    spec = adapter.spec(payload(mode=mode), workspace=tmp_path, state=tmp_path)
    argv = " ".join(spec.argv)
    assert f"--sandbox {sandbox} " in argv
    for flag in ("--ephemeral", "--ignore-user-config", "--ignore-rules", "--strict-config"):
        assert flag in spec.argv
    assert "--disable multi_agent" in argv
    assert "dangerous" not in argv
    assert "danger-full-access" not in argv
    assert "private prompt" not in argv
    assert spec.stdin == b"private prompt"
    assert spec.workspace_writable is (mode == "workspace_write")


@pytest.mark.parametrize(("mode", "edit"), [("read_only", None), ("workspace_write", "allow")])
def test_opencode_denies_everything_but_files(paths, tmp_path, monkeypatch, mode, edit):
    monkeypatch.setattr(OpenCodeAdapter, "binary", staticmethod(lambda: tmp_path / "opencode"))
    agent = OpenCodeAdapter(paths)
    monkeypatch.setattr(opencode, "version", lambda binary: "opencode v2.4.6")
    (tmp_path / "auth.json").write_text('{"p":{"type":"api","key":"fake"}}')
    agent.save_settings(
        opencode.OpenCodeSettings(model="p/m", allowed_hosts=frozenset({"api.example.com"}))
    )
    spec = agent.spec(payload(mode=mode), workspace=tmp_path, state=tmp_path)
    rules = json.loads(spec.env["OPENCODE_CONFIG_CONTENT"])["permissions"]
    assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
    allowed = {rule["action"] for rule in rules if rule["effect"] == "allow"}
    assert allowed == {"read", "glob", "grep", "list"} | ({"edit"} if edit else set())
    assert "--standalone" in " ".join(spec.argv)
    assert "fake" not in str(spec.argv) + str(spec.env)
    assert not spec.mounts[1].writable
    assert json.loads(spec.mounts[1].source.read_text())[0]["integrationID"] == "p"
    assert "--auto" not in spec.argv
    assert "private prompt" not in " ".join(spec.argv)
    assert spec.allowed_hosts == {"api.example.com"}


def test_opencode_reasoning_variant(paths, tmp_path, monkeypatch):
    monkeypatch.setattr(OpenCodeAdapter, "binary", staticmethod(lambda: tmp_path / "opencode"))
    agent = OpenCodeAdapter(paths)
    hosts = frozenset({"api.example.com"})
    monkeypatch.setattr(opencode, "version", lambda binary: "opencode v2.4.6")
    (tmp_path / "auth.json").write_text('{"p":{"type":"api","key":"fake"}}')
    agent.save_settings(opencode.OpenCodeSettings(model="p/m", allowed_hosts=hosts))
    assert agent.spec(payload(), workspace=tmp_path, state=tmp_path).argv[-1] == "p/m"
    agent.save_settings(opencode.OpenCodeSettings(model="p/m", allowed_hosts=hosts, variant="max"))
    argv = agent.spec(payload(), workspace=tmp_path, state=tmp_path).argv
    assert argv[-1] == "p/m#max"
    with pytest.raises(ValueError, match="variant"):
        opencode.OpenCodeSettings(model="p/m", allowed_hosts=hosts, variant="low; rm")


# ---------------------------------------------------------------- result text


def test_summary_is_printable_redacted_and_bounded():
    assert clean_text(f"a\x1b[2J\x00‮\ud800 {SECRET}\nb", {SECRET}) == "a[2J [REDACTED]\nb"
    files = [
        ArtifactInfo(
            name="\U0001d7d8" * 195 + f"{i:03}",
            media_type="text/plain",
            size_bytes=1,
            sha256="a" * 64,
        )
        for i in range(50)
    ]
    result = build_result(AgentOutput("\U0001d7d8" * 40_000), 1, files, 2, set())
    size = len(json.dumps(result.model_dump(mode="json"), ensure_ascii=False).encode())
    assert size <= base.MAX_RESULT_BYTES
    assert "2 links" in result.summary


# ---------------------------------------------------------------- runner


def fake_run(monkeypatch, action=lambda spec: None, **result):
    seen: list[SandboxSpec] = []

    async def run(spec):
        seen.append(spec)
        action(spec)
        done = SandboxResult(0, lines(message(f"ok {SECRET}"), DONE), b"", False, False, 5)
        return replace(done, **result)

    monkeypatch.setattr(base, "run_sandboxed", run)
    return seen


async def test_run_uses_a_session_copy_saves_rotation_and_cleans_up(adapter, paths, monkeypatch):
    rotated = AUTH.replace(b"0123456789", b"9876543210")

    def action(spec):
        state = next(m.source for m in spec.mounts if m.writable)
        assert state != adapter.auth_file.parent
        assert (state / "auth.json").read_bytes() == AUTH
        (state / "auth.json").write_bytes(rotated)
        (state / "AGENTS.md").write_text("persistent injection")
        (spec.workspace / "out.md").write_text("hola")

    fake_run(monkeypatch, action)
    context = ctx()
    result = await AgentRunner(adapter, paths)(payload(mode="workspace_write"), context)
    assert result.summary == "ok [REDACTED]"
    assert [a.name for a in result.artifacts] == ["out.md"]
    assert adapter.auth_file.read_bytes() == rotated
    assert adapter.auth_file.stat().st_mode & 0o777 == 0o600
    assert {p.name for p in adapter.auth_file.parent.iterdir()} == {"auth.json", ".lock"}
    assert list(paths.runs.iterdir()) == []
    log = paths.logs / f"{context.job_id}.log"
    assert log.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("bad", [b"", b"[1]", b"{torn", b'{"a":"' + b"x" * base.MAX_AUTH_BYTES])
async def test_damaged_session_copy_never_replaces_the_good_one(adapter, paths, monkeypatch, bad):
    def action(spec):
        (next(m.source for m in spec.mounts if m.writable) / "auth.json").write_bytes(bad)

    fake_run(monkeypatch, action)
    await AgentRunner(adapter, paths)(payload(), ctx())
    assert adapter.auth_file.read_bytes() == AUTH


async def test_session_replaced_by_a_link_is_ignored(adapter, paths, monkeypatch, tmp_path):
    other = tmp_path / "other.json"
    other.write_text('{"private": true}')

    def action(spec):
        copy = next(m.source for m in spec.mounts if m.writable) / "auth.json"
        copy.unlink()
        copy.symlink_to(other)

    fake_run(monkeypatch, action)
    await AgentRunner(adapter, paths)(payload(), ctx())
    assert adapter.auth_file.read_bytes() == AUTH


@pytest.mark.parametrize(
    ("result", "code"),
    [
        ({"exit_code": 1}, "agent_failed"),
        ({"stdout": b"garbage"}, "agent_failed"),
        ({"exit_code": 137, "timed_out": True}, "agent_timeout"),
    ],
)
async def test_failures_are_coded_not_retryable_and_leave_nothing(
    adapter, paths, monkeypatch, result, code
):
    fake_run(monkeypatch, **result)
    with pytest.raises(HandlerFailedError) as info:
        await AgentRunner(adapter, paths)(payload(), ctx())
    assert (info.value.code, info.value.retryable) == (code, False)
    assert list(paths.runs.iterdir()) == []


async def test_isolation_failure_and_missing_session(adapter, paths, monkeypatch):
    async def broken(spec):
        raise IsolationUnavailableError("x")

    monkeypatch.setattr(base, "run_sandboxed", broken)
    with pytest.raises(HandlerFailedError) as info:
        await AgentRunner(adapter, paths)(payload(), ctx())
    assert info.value.code == "isolation_unavailable"
    adapter.auth_file.unlink()
    with pytest.raises(HandlerFailedError) as info:
        await AgentRunner(adapter, paths)(payload(), ctx())
    assert info.value.code == "agent_session_missing"


async def test_rejected_artifacts_keep_the_workspace(adapter, paths, monkeypatch):
    def action(spec):
        for i in range(51):
            (spec.workspace / str(i)).write_text("x")

    fake_run(monkeypatch, action)
    with pytest.raises(HandlerFailedError) as info:
        await AgentRunner(adapter, paths)(payload(mode="workspace_write"), ctx())
    assert info.value.code == "artifacts_rejected"
    assert len(list(next(paths.runs.iterdir()).iterdir())) == 51


# ---------------------------------------------------------------- readiness


async def test_only_ready_agents_are_offered(adapter, paths, monkeypatch):
    async def working():
        return None

    async def broken():
        return "missing: bwrap"

    monkeypatch.setattr(OpenCodeAdapter, "binary", staticmethod(lambda: None))
    monkeypatch.setattr(registry, "check_isolation", working)
    built = await registry.build_registry(paths)
    assert built.job_types() == [JobType.AGENT_CODEX, JobType.ECHO]
    assert built.get("agent_codex").timeout_for(payload(timeout_seconds=600)) == 660
    only_echo = await registry.build_registry(paths, wanted=[Capability.ECHO])
    assert only_echo.job_types() == [JobType.ECHO]
    monkeypatch.setattr(registry, "check_isolation", broken)
    assert (await registry.build_registry(paths)).job_types() == [JobType.ECHO]


# ---------------------------------------------------------------- simulated CLI, real sandbox


async def test_simulated_cli_inside_the_real_sandbox(paths, tmp_path, monkeypatch):
    if reason := await check_isolation():
        pytest.skip(f"isolation unavailable: {reason}")
    cli = tmp_path / "pkg" / "bin" / "codex"
    cli.parent.mkdir(parents=True)
    cli.write_text(
        "#!/usr/bin/bash\n"
        'prompt=$(cat); echo "$prompt" > /workspace/out.txt; ls $CODEX_HOME >&2\n'
        f"echo '{json.dumps(message('listo'))}'; echo '{json.dumps(DONE)}'\n"
    )
    cli.chmod(0o755)
    monkeypatch.setattr(codex, "native_binary", lambda: cli)
    agent = CodexAdapter(paths)
    agent.auth_file.parent.mkdir(parents=True)
    agent.auth_file.write_bytes(AUTH)
    monkeypatch.setattr(base, "run_sandboxed", run_sandboxed)
    context = ctx()
    result = await AgentRunner(agent, paths)(payload(mode="workspace_write"), context)
    assert result.summary == "listo"
    stored = paths.artifacts / str(context.job_id) / "out.txt"
    assert stored.read_text() == "private prompt\n"
    assert Mount(cli.parent.parent, "/opt/codex").writable is False


def test_opencode_needs_a_session_for_the_chosen_provider(paths, monkeypatch, tmp_path):
    monkeypatch.setattr(OpenCodeAdapter, "binary", staticmethod(lambda: tmp_path / "opencode"))
    agent = OpenCodeAdapter(paths)
    monkeypatch.setattr(opencode, "version", lambda binary: "opencode v2.4.6")
    (tmp_path / "auth.json").write_text('{"p":{"type":"api","key":"fake"}}')
    agent.save_settings(
        opencode.OpenCodeSettings(model="opencode-go/m", allowed_hosts=frozenset({"opencode.ai"}))
    )
    agent.auth_file.parent.mkdir(parents=True)
    agent.auth_file.write_text('{"opencode": {"type": "api", "key": "x"}}')
    assert "provider opencode-go" in (agent.problem() or "")
    agent.auth_file.write_text('{"opencode-go": {"type": "api", "key": "x"}}')
    assert agent.problem() is None
    assert agent.login_command()[0][-2:] == ["--standalone", "opencode-go"]
    monkeypatch.setattr(opencode, "version", lambda binary: "1.19.6")
    assert "2.x required" in agent.problem()


def test_opencode_answer_cut_by_the_output_limit(paths):
    tokens = {"input": 1, "output": 2, "reasoning": 30}
    finish = oc("step_finish", reason="length", tokens=tokens)
    out = OpenCodeAdapter(paths).parse(lines(oc("step_start"), oc("text", text="a"), finish))
    assert out is not None
    assert (out.complete, out.usage.output_tokens) == (False, 32)


async def test_a_cut_answer_fails_an_api_job(adapter, paths, monkeypatch):
    fake_run(monkeypatch, lambda spec: None)
    monkeypatch.setattr(adapter, "parse", lambda stdout: AgentOutput("a", complete=False))
    with pytest.raises(HandlerFailedError) as info:
        await AgentRunner(adapter, paths)(payload(), ctx())
    assert info.value.code == "agent_failed"


def test_antigravity_session_and_permissions(paths, tmp_path, monkeypatch):
    from ponki_worker.agents import AntigravityAdapter

    agent = AntigravityAdapter(paths)
    monkeypatch.setattr(agent, "binary", lambda: tmp_path / "agy")
    assert agent.problem()
    argv, env = agent.login_command()
    assert argv[1:] == ["login", "--no-browser"]
    assert env["HOME"] == str(paths.session("antigravity"))
    assert "nonexistent" in env["DBUS_SESSION_BUS_ADDRESS"]
    assert "GEMINI_API_KEY" not in env
    (paths.session("antigravity") / "model").write_text("test-model")
    spec = agent.spec(payload(), workspace=tmp_path, state=tmp_path)
    assert spec.allowed_hosts == {
        "oauth2.googleapis.com",
        "www.googleapis.com",
        "aicode.googleapis.com",
        "cloudcode-pa.googleapis.com",
        "daily-cloudcode-pa.googleapis.com",
        "antigravity.googleapis.com",
    }
    assert not spec.workspace_writable
    assert "private prompt" not in str(spec.argv)
    assert json.loads(spec.stdin)["message"]["content"] == "private prompt"
    assert spec.argv[spec.argv.index("--model") + 1] == "test-model"
    rules = json.loads(spec.argv[spec.argv.index("--settings") + 1])["permissions"]
    assert {"command(*)", "write_file(*)", "read_file(/home/agent)"} <= set(rules["deny"])
    assert "--dangerously-skip-permissions" not in spec.argv
    assert (
        agent.parse(lines({"event": "result", "result": {"status": "ERROR", "response": "bad"}}))
        is None
    )
    assert agent.parse(lines({"event": "step_update", "text_delta": "unfinished"})) is None


@pytest.mark.parametrize("unified", [False, True])
async def test_antigravity_in_real_sandbox_with_simulated_cli(
    paths, tmp_path, monkeypatch, unified
):
    from ponki_worker.agents import AntigravityAdapter

    if reason := await check_isolation():
        pytest.skip(reason)
    agent = AntigravityAdapter(paths)
    cli = tmp_path / "agy"
    event = {
        "event": "result",
        "result": {
            "status": "SUCCESS",
            "response": "ok",
            "usage": {"input_tokens": 15, "output_tokens": 2},
        },
    }
    cli.write_text(
        "#!/usr/bin/bash\nset -eu\n"
        'token="$HOME/.gemini/antigravity-cli/antigravity-oauth-token"\n'
        'if test -f "$HOME/.gemini/antigravity-unified-session"; then token="$token-unified"; fi\n'
        'test -s "$token"\n'
        'printf refreshed > "$token"\n'
        'read -r prompt\necho "$prompt" > /workspace/out.txt\n'
        f"echo '{json.dumps(event)}'\n"
    )
    cli.chmod(0o755)
    monkeypatch.setattr(agent, "binary", lambda: cli)
    agent.auth_file.parent.mkdir(parents=True)
    if unified:
        (paths.session("antigravity") / ".gemini/antigravity-unified-session").touch()
    base.write_private(agent.auth_file, SECRET.encode())
    monkeypatch.setattr(base, "run_sandboxed", run_sandboxed)
    context = ctx()
    result = await AgentRunner(agent, paths)(payload(mode="workspace_write"), context)
    assert result.summary == "ok"
    assert agent.auth_file.read_bytes() == b"refreshed"
    assert result.usage.input_tokens == 15
    assert "private prompt" not in (paths.logs / f"{context.job_id}.log").read_text()


async def test_opencode_two_quiz_turns_keep_selected_variant(paths, tmp_path, monkeypatch):
    from ponki_worker.providers.opencode import OpenCodeProvider

    model = "opencode-go/deepseek-v4.1-flash"
    provider = OpenCodeProvider(paths, model=model)
    provider.adapter.save_settings(
        opencode.OpenCodeSettings(model=model, variant="max", allowed_hosts={"opencode.ai"})
    )
    provider.adapter.auth_file.parent.mkdir(parents=True)
    provider.adapter.auth_file.write_text('{"opencode-go":{"type":"api","key":"test-key"}}')
    executable = tmp_path / "opencode"
    executable.write_text(
        """#!/usr/bin/python3
import sys, json
if sys.argv[1] == "--version":
    print("opencode v2.4.6")
elif sys.argv[1] == "auth":
    assert json.load(sys.stdin)[0]["value"]["key"] == "test-key"
else:
    assert sys.argv[sys.argv.index("--model")+1] == "opencode-go/deepseek-v4.1-flash#max"
    assert "--standalone" in sys.argv and "--auto" not in sys.argv
    if sys.stdin.read() == "second":
        assert sys.argv[sys.argv.index("--session")+1] == "ses_example"
    print(json.dumps({"type":"text","sessionID":"ses_example","part":{"text":"answer"}}))
    print(json.dumps({"type":"step_finish","part":{"reason":"stop"}}))
"""
    )
    executable.chmod(0o700)
    monkeypatch.setattr(provider.adapter, "binary", lambda: executable)
    try:
        for prompt in ("first", "second"):
            result = await provider._turn(prompt, [], cumulative=True, timeout_seconds=5)
            assert result.summary == "answer"
    finally:
        await provider.close()


def test_antigravity_unified_session_discovery(paths):
    from ponki_worker.agents import AntigravityAdapter

    adapter = AntigravityAdapter(paths)
    legacy = adapter.auth_file
    legacy.parent.mkdir(parents=True)
    unified = legacy.with_name("antigravity-oauth-token-unified")
    unified.touch()
    assert adapter.auth_file == unified
    legacy.touch()
    assert adapter.auth_file == legacy
    (paths.session("antigravity") / ".gemini/antigravity-unified-session").touch()
    assert adapter.auth_file == unified
    unified.unlink()
    assert adapter.auth_file == unified  # Never fall back to a different account.
