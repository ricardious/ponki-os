"""Sandbox tests. Those marked ``isolation`` start the real chain and need Linux + systemd."""

import asyncio
import os
import socket
import subprocess
from pathlib import Path

import pytest

from ponki_worker.isolation import sandbox
from ponki_worker.isolation.sandbox import (
    IsolationUnavailableError,
    Mount,
    SandboxSpec,
    build_command,
    check_isolation,
    run_sandboxed,
)


@pytest.fixture(scope="module")
def real_chain():
    if reason := asyncio.run(check_isolation()):
        if os.environ.get("PONKI_REQUIRE_ISOLATION") == "1":
            pytest.fail(f"isolation required but unavailable: {reason}")
        pytest.skip(f"isolation unavailable: {reason}")


def spec(tmp_path: Path, script: str = "true", **kw) -> SandboxSpec:
    kw.setdefault("timeout_seconds", 20)
    return SandboxSpec(argv=("/usr/bin/bash", "-c", script), workspace=tmp_path, **kw)


def agent_units() -> str:
    return subprocess.run(
        ["systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", "ponki-agent-*"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout


# ---------------------------------------------------------------- command


def test_command_has_the_flags_the_isolation_depends_on(tmp_path):
    cmd = build_command(spec(tmp_path, env={"HTTPS_PROXY": "http://evil"}), unit="u", proxy_port=9)
    for flag in ("--splice-only", "--unshare-all", "--clearenv", "--new-session"):
        assert flag in cmd
    assert cmd[cmd.index("-T") + 1] == "9"
    assert [cmd[cmd.index(f) + 1] for f in ("-t", "-u", "-U")] == ["none"] * 3
    assert cmd[cmd.index("/workspace") - 2] == "--ro-bind"
    assert "http://evil" not in cmd
    assert "--bind" not in cmd


def test_prompt_never_appears_in_the_command_line(tmp_path):
    cmd = build_command(spec(tmp_path, stdin=b"private"), unit="u", proxy_port=9)
    assert not any("private" in part for part in cmd)


@pytest.mark.parametrize("target", ["relative", "/a/../etc"])
def test_bad_mount_targets_are_rejected(tmp_path, target):
    with pytest.raises(ValueError, match="mount"):
        build_command(spec(tmp_path, mounts=(Mount(tmp_path, target),)), unit="u", proxy_port=9)


async def test_missing_tool_means_nothing_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "TOOLS", ("no-such-tool",))
    with pytest.raises(IsolationUnavailableError, match="no-such-tool"):
        await run_sandboxed(spec(tmp_path))
    assert "no-such-tool" in (await check_isolation() or "")


# ---------------------------------------------------------------- real chain


@pytest.mark.usefixtures("real_chain")
async def test_stdin_output_and_exit_code(tmp_path):
    result = await run_sandboxed(spec(tmp_path, "cat; echo err >&2; exit 7", stdin=b"hi $HOME %n"))
    assert (result.exit_code, result.stdout, result.stderr) == (7, b"hi $HOME %n", b"err\n")
    assert not result.timed_out


@pytest.mark.usefixtures("real_chain")
async def test_host_files_and_environment_are_invisible(tmp_path, monkeypatch):
    monkeypatch.setenv("PONKI_ADMIN_TOKEN", "must-not-leak")
    home = Path.home()
    paths = [home, Path("/run/user"), Path("/var/run/docker.sock"), Path("/etc/passwd"), tmp_path]
    script = "env; " + "; ".join(f"test -e '{p}' && echo 'VISIBLE {p}'" for p in paths)
    out = (await run_sandboxed(spec(tmp_path, script))).stdout.decode()
    assert "HOME=/home/agent" in out
    assert "VISIBLE" not in out
    assert "must-not-leak" not in out
    assert str(home) not in out


@pytest.mark.usefixtures("real_chain")
async def test_workspace_is_read_only_unless_requested(tmp_path):
    script = "echo x > /workspace/f; echo x > /usr/f; true"
    await run_sandboxed(spec(tmp_path, script))
    assert list(tmp_path.iterdir()) == []
    await run_sandboxed(spec(tmp_path, script, workspace_writable=True))
    assert [p.name for p in tmp_path.iterdir()] == ["f"]


def local_addresses() -> list[str]:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # no packet is sent
        except OSError:
            return ["127.0.0.1"]
        return ["127.0.0.1", s.getsockname()[0]]


@pytest.mark.usefixtures("real_chain")
async def test_only_the_proxy_is_reachable(tmp_path):
    server = await asyncio.start_server(lambda _r, w: w.close(), "0.0.0.0", 0)  # noqa: S104
    port = server.sockets[0].getsockname()[1]
    targets = [(a, port) for a in local_addresses()] + [("1.1.1.1", 443), ("169.254.169.254", 80)]
    probes = "\n".join(
        f"timeout 3 bash -c 'exec 3<>/dev/tcp/{h}/{p}' 2>/dev/null && echo OPEN {h}"
        for h, p in targets
    )
    script = f"""{probes}
    tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' '
    exec 3<>/dev/tcp/127.0.0.1/${{HTTPS_PROXY##*:}}
    printf 'CONNECT evil.com:443 HTTP/1.1\\r\\n\\r\\n' >&3; head -1 <&3"""
    async with server:
        result = await run_sandboxed(spec(tmp_path, script))
    assert result.stdout.split(b"\n")[:2] == [b"lo", b"HTTP/1.1 403 Forbidden\r"]


@pytest.mark.usefixtures("real_chain")
async def test_timeout_kills_the_whole_tree(tmp_path):
    result = await run_sandboxed(
        spec(tmp_path, "setsid sleep 300 & trap '' TERM; sleep 300; sleep 300", timeout_seconds=2)
    )
    assert result.timed_out
    assert result.exit_code != 0
    assert agent_units() == ""


@pytest.mark.usefixtures("real_chain")
async def test_cancellation_stops_the_unit(tmp_path):
    task = asyncio.create_task(
        run_sandboxed(spec(tmp_path, "touch /workspace/up; sleep 300", workspace_writable=True))
    )
    async with asyncio.timeout(10):
        while not (tmp_path / "up").exists():  # noqa: ASYNC110 - other process
            await asyncio.sleep(0.05)
    assert "ponki-agent-" in agent_units()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert agent_units() == ""


@pytest.mark.usefixtures("real_chain")
@pytest.mark.parametrize("delay", [0.0, 0.005, 0.01, 0.02, 0.04, 0.08])
async def test_cancellation_while_starting_leaves_nothing(tmp_path, delay):
    task = asyncio.create_task(run_sandboxed(spec(tmp_path, "sleep 300")))
    await asyncio.sleep(delay)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)
    assert agent_units() == ""


@pytest.mark.usefixtures("real_chain")
async def test_memory_limit_kills_the_process(tmp_path):
    script = "head -c 500M /dev/zero | tail -c 400M | wc -c"
    result = await run_sandboxed(spec(tmp_path, script, memory_max="100M"))
    assert b"419430400" not in result.stdout


@pytest.mark.usefixtures("real_chain")
async def test_output_is_capped_without_blocking(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_OUTPUT_BYTES", 1000)
    result = await run_sandboxed(spec(tmp_path, "head -c 5M /dev/zero"))
    assert (result.exit_code, len(result.stdout), result.output_truncated) == (0, 1000, True)


@pytest.mark.usefixtures("real_chain")
async def test_chain_failure_is_not_reported_as_agent_failure(tmp_path):
    with pytest.raises(IsolationUnavailableError, match="did not start"):
        await run_sandboxed(spec(tmp_path, memory_max="not-a-size"))
