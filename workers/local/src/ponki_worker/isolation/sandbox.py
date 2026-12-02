"""Run one untrusted process: systemd user unit -> pasta -> bubblewrap (ADR-0009).

* systemd bounds memory, tasks, file size and wall time; stopping the unit kills the tree.
* pasta ``--splice-only`` gives a network namespace with loopback only and forwards exactly one
  port: the :class:`AllowlistProxy` started for this run. There is no route, LAN or DNS.
* bubblewrap exposes a read-only ``/usr``, a few ``/etc`` entries, the job workspace and the
  mounts listed explicitly. Environment, home, sockets and PonkiOS credentials stay out.

There is no unsandboxed fallback: if the chain cannot start, nothing runs.
"""

import asyncio
import contextlib
import shutil
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ponki_worker.errors import PonkiError
from ponki_worker.isolation.proxy import AllowlistProxy

TOOLS = ("systemd-run", "systemctl", "pasta", "bwrap")
ETC_ENTRIES = ("/etc/ssl", "/etc/pki", "/etc/crypto-policies", "/etc/ca-certificates")
HOME = "/home/agent"
WORKSPACE = "/workspace"
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
STOP_GRACE_SECONDS = 5
_MARKER = b"ponki-sandbox-started\n"
_READY = f"printf '{_MARKER.decode().strip()}\\n' >&2; exec \"$@\""


class IsolationUnavailableError(PonkiError):
    """The isolation chain is missing or did not start; the process was not run."""


@dataclass(frozen=True, slots=True)
class Mount:
    """Extra host path visible in the sandbox. Read-only unless stated otherwise."""

    source: Path
    target: str
    writable: bool = False


@dataclass(frozen=True, slots=True)
class SandboxSpec:
    argv: tuple[str, ...]
    workspace: Path
    timeout_seconds: int
    workspace_writable: bool = False
    allowed_hosts: frozenset[str] = frozenset()
    mounts: tuple[Mount, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    stdin: bytes = b""
    memory_max: str = "4G"
    tasks_max: int = 512


@dataclass(frozen=True, slots=True)
class SandboxResult:
    exit_code: int
    stdout: bytes
    stderr: bytes
    timed_out: bool
    output_truncated: bool
    duration_ms: int


def missing_tools() -> list[str]:
    if sys.platform != "linux":
        return ["linux"]
    return [tool for tool in TOOLS if shutil.which(tool) is None]


def build_command(spec: SandboxSpec, *, unit: str, proxy_port: int) -> list[str]:
    """Full argv. Pure, so the flags that matter can be asserted in unit tests."""
    if not spec.argv or spec.timeout_seconds < 1:
        raise ValueError("argv and a positive timeout are required")
    for mount in spec.mounts:
        target = PurePosixPath(mount.target)
        if not target.is_absolute() or ".." in target.parts:
            raise ValueError(f"invalid mount target {mount.target!r}")
    proxy = f"http://127.0.0.1:{proxy_port}"
    env = {
        **spec.env,
        "PATH": "/usr/bin",
        "HOME": HOME,
        "LANG": "C.UTF-8",
        "HTTPS_PROXY": proxy,
        "https_proxy": proxy,
        "HTTP_PROXY": proxy,
        "http_proxy": proxy,
    }
    command = [
        "systemd-run",
        "--user",
        "--pipe",
        "--wait",
        "--collect",
        "--quiet",
        "--expand-environment=no",
        f"--unit={unit}",
        "--property=MemoryMax=" + spec.memory_max,
        "--property=MemorySwapMax=0",
        f"--property=TasksMax={spec.tasks_max}",
        f"--property=RuntimeMaxSec={spec.timeout_seconds}",
        "--property=KillSignal=SIGKILL",  # untrusted tree: no grace period to exploit
        f"--property=TimeoutStopSec={STOP_GRACE_SECONDS}",
        "--property=LimitFSIZE=100M",
        "--property=LimitCORE=0",
        shutil.which("pasta") or "pasta",
        "--quiet",
        "--splice-only",
        *("-t", "none", "-u", "none", "-U", "none"),
        *("-T", str(proxy_port)),
        "--",
        shutil.which("bwrap") or "bwrap",
        "--unshare-all",
        "--share-net",  # pasta's namespace, not the host's
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        *("--cap-drop", "ALL"),
        *("--uid", "1000", "--gid", "1000"),
        *("--ro-bind", "/usr", "/usr"),
        *("--symlink", "usr/bin", "/bin"),
        *("--symlink", "usr/lib", "/lib"),
        *("--symlink", "usr/lib64", "/lib64"),
        *("--proc", "/proc"),
        *("--dev", "/dev"),
        *("--tmpfs", "/tmp"),  # noqa: S108 - private tmpfs inside the sandbox
        *("--tmpfs", HOME),
    ]
    for entry in ETC_ENTRIES:
        command += ["--ro-bind-try", entry, entry]
    for mount in spec.mounts:
        flag = "--bind" if mount.writable else "--ro-bind"
        command += [flag, str(mount.source.resolve(strict=True)), mount.target]
    command += [
        "--bind" if spec.workspace_writable else "--ro-bind",
        str(spec.workspace.resolve(strict=True)),
        WORKSPACE,
    ]
    for name, value in env.items():
        command += ["--setenv", name, value]
    # The marker on stderr proves the chain started, so its failures are never mistaken for
    # the agent's own exit code.
    command += ["--chdir", WORKSPACE, "--", "/usr/bin/bash", "-c", _READY, "sandbox", *spec.argv]
    return command


async def run_sandboxed(spec: SandboxSpec) -> SandboxResult:
    """Run to completion, timeout or cancellation. The unit never outlives this call."""
    if missing := missing_tools():
        raise IsolationUnavailableError(f"missing: {', '.join(missing)}")
    unit = f"ponki-agent-{uuid.uuid4().hex}.service"
    started = time.monotonic()
    async with AllowlistProxy(spec.allowed_hosts) as proxy:
        process = await asyncio.create_subprocess_exec(
            *build_command(spec, unit=unit, proxy_port=proxy.port),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        work = asyncio.gather(
            _feed(process.stdin, spec.stdin),
            _read_capped(process.stdout, keep_tail=True),
            _read_capped(process.stderr),
            process.wait(),
        )
        try:
            # systemd enforces the limit; this one only covers a stuck systemd-run.
            async with asyncio.timeout(spec.timeout_seconds + 2 * STOP_GRACE_SECONDS):
                _, (stdout, cut_out), (stderr, cut_err), code = await work
        except TimeoutError:
            raise IsolationUnavailableError("the sandbox unit did not stop in time") from None
        finally:
            await asyncio.shield(_stop(unit, process))
    elapsed = time.monotonic() - started
    _, marker, after = stderr.partition(_MARKER)
    if not marker:
        raise IsolationUnavailableError(f"isolation chain did not start (exit {code})")
    timed_out = code != 0 and elapsed >= spec.timeout_seconds
    return SandboxResult(
        exit_code=code,
        stdout=stdout,
        stderr=after,
        timed_out=timed_out,
        output_truncated=cut_out or cut_err,
        duration_ms=int(elapsed * 1000),
    )


async def check_isolation() -> str | None:
    """Run a trivial sandboxed process. ``None`` if it works, else the reason it does not."""
    with tempfile.TemporaryDirectory(prefix="ponki-check-") as tmp:
        try:
            result = await run_sandboxed(
                SandboxSpec(argv=("/usr/bin/true",), workspace=Path(tmp), timeout_seconds=15)
            )
        except (IsolationUnavailableError, OSError) as exc:
            return str(exc)
    return None if result.exit_code == 0 else f"self-test exited with {result.exit_code}"


async def _feed(stream: asyncio.StreamWriter | None, data: bytes) -> None:
    if stream is None:
        return
    with contextlib.suppress(OSError):
        stream.write(data)
        await stream.drain()
    stream.close()
    with contextlib.suppress(OSError):
        await stream.wait_closed()


async def _read_capped(
    stream: asyncio.StreamReader | None, *, keep_tail: bool = False
) -> tuple[bytes, bool]:
    """Keep ``MAX_OUTPUT_BYTES`` and drain the rest so the process never blocks.

    Agents print their final message last, so stdout keeps its tail; stderr keeps its head,
    where the start marker is.
    """
    kept = bytearray()
    truncated = False
    while stream is not None and (chunk := await stream.read(65536)):
        kept += chunk
        if len(kept) > MAX_OUTPUT_BYTES:
            truncated = True
            if keep_tail:
                del kept[:-MAX_OUTPUT_BYTES]
            else:
                del kept[MAX_OUTPUT_BYTES:]
    return bytes(kept), truncated


async def _stop(unit: str, process: asyncio.subprocess.Process) -> None:
    """Always stop the unit: killing ``systemd-run`` alone would leave it running.

    The client dies first so it cannot request the start after the stop. If the unit already
    finished, it was collected and systemctl fails harmlessly.
    """
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    await process.wait()
    stop = await asyncio.create_subprocess_exec(
        "systemctl",
        "--user",
        "stop",
        unit,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await stop.wait()
