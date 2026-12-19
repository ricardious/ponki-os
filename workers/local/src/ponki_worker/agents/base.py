"""Common agent run: private session copy -> sandbox -> parse -> artifacts -> local log."""

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, ClassVar, Protocol
from uuid import uuid4

from ponki_contracts.jobs import (
    AgentMode,
    AgentRunPayload,
    AgentRunResult,
    AgentUsage,
    ArtifactInfo,
    Capability,
    JobType,
)
from ponki_worker.agents import artifacts
from ponki_worker.credentials import default_config_dir
from ponki_worker.handlers import HandlerFailedError, JobContext
from ponki_worker.isolation import (
    IsolationUnavailableError,
    SandboxResult,
    SandboxSpec,
    run_sandboxed,
)
from ponki_worker.logs import log_event

logger = logging.getLogger("ponki_worker.agents")

DATA_DIR_ENV = "PONKI_DATA_DIR"
RETENTION_SECONDS = 30 * 24 * 3600
# Session copies left by a crash; longer than any run can last.
STALE_SESSION_SECONDS = 2 * 3600
SESSION_PREFIX = "session-"
MAX_AUTH_BYTES = 256 * 1024
WORKSPACE_IMAGE_TYPES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


def workspace_images(workspace: Path) -> list[Path]:
    """Return regular image files placed at the root of an isolated agent workspace."""
    if not workspace.is_dir():
        return []
    return [
        entry
        for entry in sorted(workspace.iterdir(), key=lambda p: p.name)
        if not entry.is_symlink()
        and entry.is_file()
        and entry.suffix.lower() in WORKSPACE_IMAGE_TYPES
    ]


def stage_workspace_images(workspace: Path, images: Sequence[tuple[str, bytes]]) -> list[str]:
    """Write validated image attachments into an isolated workspace with safe filenames."""
    staged: list[str] = []
    for idx, (name, raw) in enumerate(images):
        ext = Path(name).suffix.lower()
        if ext not in WORKSPACE_IMAGE_TYPES or not raw:
            continue
        safe_name = f"image_{idx}{ext}"
        write_private(workspace / safe_name, raw)
        staged.append(safe_name)
    return staged


MIN_SECRET_LENGTH = 16
# Leaves room in the API's 64 KiB body for the lease token and JSON envelope.
MAX_RESULT_BYTES = 60_000
MAX_SUMMARY_CHARS = 16_000
# Session copy, artifact hashing and unit teardown happen outside the agent's own limit.
OVERHEAD_SECONDS = 60.0


def default_data_dir() -> Path:
    if explicit := os.environ.get(DATA_DIR_ENV):
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base).expanduser() / "ponki"


@dataclass(frozen=True, slots=True)
class AgentPaths:
    """Where agent sessions (config) and run output (data) live. Never the personal ones."""

    config_dir: Path = field(default_factory=default_config_dir)
    data_dir: Path = field(default_factory=default_data_dir)

    def session(self, name: str) -> Path:
        return self.config_dir / "agents" / name

    @property
    def artifacts(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    @property
    def runs(self) -> Path:
        return self.data_dir / "runs"


@dataclass(frozen=True, slots=True)
class AgentOutput:
    summary: str
    usage: AgentUsage | None = None
    complete: bool = True  # False: cut by the model's output limit


class AgentAdapter(Protocol):
    name: ClassVar[str]
    job_type: ClassVar[JobType]
    capability: ClassVar[Capability]

    def problem(self) -> str | None:
        """Why this agent cannot run here, or ``None``."""
        ...

    @property
    def auth_file(self) -> Path:
        """Session file dedicated to PonkiOS."""
        ...

    def spec(self, payload: AgentRunPayload, *, workspace: Path, state: Path) -> SandboxSpec:
        """``state`` holds a private copy of ``auth_file`` for this run only."""
        ...

    def parse(self, stdout: bytes) -> AgentOutput | None:
        """``None`` when the agent did not finish with a final message."""
        ...


def json_events(stdout: bytes) -> Iterator[dict[str, Any]]:
    """Decode JSONL, skipping anything else (the first line may be cut by the output cap)."""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


class AgentRunner:
    """Job handler for one adapter. Runs one job at a time: the session may be rotated."""

    def __init__(self, adapter: AgentAdapter, paths: AgentPaths) -> None:
        self._adapter = adapter
        self._paths = paths
        self._lock = asyncio.Lock()

    @staticmethod
    def timeout_for(payload: AgentRunPayload) -> float:
        return payload.timeout_seconds + OVERHEAD_SECONDS

    async def __call__(self, payload: AgentRunPayload, ctx: JobContext) -> AgentRunResult:
        async with self._lock:
            await ctx.checkpoint()
            return await self._run(payload, ctx)

    async def run_local(
        self,
        prompt: str,
        *,
        timeout_seconds: int = 900,
        images: Sequence[tuple[str, bytes]] | None = None,
    ) -> AgentOutput:
        """Run read-only in an empty workspace, outside the API: nothing reaches the cloud.

        The log holds the owner's material, so it is kept only when the run fails. A cut answer
        is returned with ``complete=False``: it was paid for and may be partly usable.
        """
        # The 32k limit of the contract belongs to API jobs; this prompt never travels there.
        payload = AgentRunPayload(prompt="local", timeout_seconds=timeout_seconds).model_copy(
            update={"prompt": prompt}
        )
        runs = self._paths.runs
        for directory in (self._paths.logs, runs):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        async with self._lock:
            with (
                tempfile.TemporaryDirectory(prefix=SESSION_PREFIX, dir=runs) as workspace,
                tempfile.TemporaryDirectory(prefix=SESSION_PREFIX, dir=runs) as state,
            ):
                ws_path = Path(workspace)
                if images:
                    stage_workspace_images(ws_path, images)
                result, secrets = await self._execute(payload, ws_path, Path(state))
        output = self._adapter.parse(result.stdout)
        if result.timed_out or result.exit_code != 0 or output is None:
            log = self._paths.logs / f"local-{uuid4()}.log"
            self._write_log(log, result)
            reason = "timed out" if result.timed_out else "gave no usable result"
            code = "agent_timeout" if result.timed_out else "agent_failed"
            raise HandlerFailedError(code, f"{self._adapter.name} {reason}; see {log}")
        return replace(output, summary=clean_text(output.summary, secrets))

    def _write_log(self, path: Path, result: SandboxResult) -> None:
        if self._adapter.name == "antigravity":
            result = replace(result, stdout=b"", stderr=b"")
        write_log(path, result)

    async def _run(self, payload: AgentRunPayload, ctx: JobContext) -> AgentRunResult:
        job = str(ctx.job_id)
        paths = self._paths
        for directory in (paths.artifacts, paths.logs, paths.runs):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        purge_old(paths.logs)
        purge_old(paths.runs)
        purge_old(paths.runs, STALE_SESSION_SECONDS, prefix=SESSION_PREFIX)
        workspace = paths.runs / f"{job}-{ctx.attempt}"
        workspace.mkdir(mode=0o700)
        keep_workspace = False
        try:
            with tempfile.TemporaryDirectory(prefix=SESSION_PREFIX, dir=paths.runs) as tmp:
                result, secrets = await self._execute(payload, workspace, Path(tmp))
            self._write_log(paths.logs / f"{job}.log", result)
            output = self._adapter.parse(result.stdout)
            if result.timed_out:
                raise HandlerFailedError("agent_timeout", "the agent exceeded its time limit")
            if result.exit_code != 0 or output is None or not output.complete:
                raise HandlerFailedError(
                    "agent_failed",
                    f"{self._adapter.name} exited with code {result.exit_code} and no usable "
                    "result; see the local log",
                )
            found: list[ArtifactInfo] = []
            refused = 0
            if payload.mode is AgentMode.WORKSPACE_WRITE:
                try:
                    found, refused = await asyncio.to_thread(
                        artifacts.collect, workspace, paths.artifacts / job
                    )
                except (artifacts.ArtifactLimitError, OSError) as exc:
                    keep_workspace = True  # the run was paid for: leave the files for review
                    log_event(
                        logger,
                        logging.WARNING,
                        "agent.artifacts_rejected",
                        job_id=job,
                        reason=type(exc).__name__,
                    )
                    raise HandlerFailedError(
                        "artifacts_rejected", "files exceed the limits or could not be stored"
                    ) from None
            return build_result(output, result.duration_ms, found, refused, secrets)
        finally:
            if not keep_workspace:
                shutil.rmtree(workspace, ignore_errors=True)

    async def _execute(
        self, payload: AgentRunPayload, workspace: Path, state: Path
    ) -> tuple[SandboxResult, set[str]]:
        # The worker service and a CLI command may want the same session, which can be rotated.
        async with session_lock(self._adapter.auth_file):
            return await self._execute_locked(payload, workspace, state)

    async def _execute_locked(
        self, payload: AgentRunPayload, workspace: Path, state: Path
    ) -> tuple[SandboxResult, set[str]]:
        stored = self._adapter.auth_file
        working = state / stored.name
        opaque = self._adapter.name == "antigravity"
        before = read_auth(stored, opaque=opaque)
        if before is None:
            raise HandlerFailedError("agent_session_missing", "the agent session is not usable")
        write_private(working, before)
        secrets = secret_values(before)
        try:
            result = await run_sandboxed(
                self._adapter.spec(payload, workspace=workspace, state=state)
            )
        except (IsolationUnavailableError, OSError) as exc:
            log_event(
                logger, logging.ERROR, "agent.isolation_unavailable", reason=type(exc).__name__
            )
            raise HandlerFailedError(
                "isolation_unavailable", "the sandbox did not start; the agent was not run"
            ) from None
        finally:
            # The CLI may have refreshed its tokens, even if the run was cancelled.
            after = read_auth(working, opaque=opaque)
            if after is not None and after != before:
                write_private(stored, after)
                secrets |= secret_values(after)
        return result, secrets


# ---------------------------------------------------------------- result


def build_result(
    output: AgentOutput,
    duration_ms: int,
    found: list[ArtifactInfo],
    refused: int,
    secrets: set[str],
) -> AgentRunResult:
    """The only agent text that leaves the PC: redacted, printable and within the body limit."""
    text = clean_text(output.summary, secrets) or "(no text)"
    note = f"\n\n[PonkiOS: {refused} links or special files were not collected]" if refused else ""
    limit = MAX_SUMMARY_CHARS - len(note)
    while True:
        result = AgentRunResult(
            summary=text[:limit] + note,
            duration_ms=duration_ms,
            usage=output.usage,
            artifacts=found,
        )
        size = len(json.dumps(result.model_dump(mode="json"), ensure_ascii=False).encode())
        if size <= MAX_RESULT_BYTES or limit <= 1:
            return result
        limit //= 2


def clean_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Drop control, escape, bidi and surrogate characters; redact known session secrets."""
    visible = "".join(c for c in text if c in "\n\t" or c.isprintable())
    for secret in sorted(secrets, key=len, reverse=True):
        visible = visible.replace(secret, "[REDACTED]")
    return visible.strip()


# ---------------------------------------------------------------- session files


@contextlib.asynccontextmanager
async def session_lock(auth_file: Path) -> AsyncIterator[None]:
    """Exclusive between processes; waits without blocking the event loop."""
    if not auth_file.parent.is_dir():  # no session: the caller reports it
        yield
        return
    fd = os.open(auth_file.parent / ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(0.2)
        yield
    finally:
        os.close(fd)  # releases the lock


def read_auth(path: Path, *, opaque: bool = False) -> bytes | None:
    """A bounded JSON object or opaque CLI credential; anything else is treated as absent."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fh:
            data = fh.read(MAX_AUTH_BYTES + 1)
        valid = 0 < len(data) <= MAX_AUTH_BYTES and (opaque or isinstance(json.loads(data), dict))
    except (OSError, ValueError):
        return None
    return data if valid else None


def write_private(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # created 0600
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def secret_values(data: bytes) -> set[str]:
    found: set[str] = set()

    def walk(value: object) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and len(value) >= MIN_SECRET_LENGTH:
            found.add(value)

    try:
        walk(json.loads(data))
    except ValueError:
        walk(data.decode("utf-8", errors="ignore").strip())
    return found


# ---------------------------------------------------------------- local files


def write_log(path: Path, result: SandboxResult) -> None:
    header = f"exit={result.exit_code} timed_out={result.timed_out} ms={result.duration_ms}\n"
    write_private(path, header.encode() + result.stdout + b"\n--- stderr ---\n" + result.stderr)


def purge_old(directory: Path, max_age: float = RETENTION_SECONDS, *, prefix: str = "") -> None:
    limit = time.time() - max_age
    for entry in directory.glob(f"{prefix}*"):
        with contextlib.suppress(OSError):
            if entry.lstat().st_mtime >= limit:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink()


def is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def find_binary(name: str, *candidates: Path) -> Path | None:
    """``PATH`` first, then known user locations: systemd user services have a short PATH."""
    on_path = shutil.which(name)
    for candidate in (*([Path(on_path)] if on_path else []), *candidates):
        if candidate.is_file():
            return candidate.resolve()
    return None


__all__ = [
    "AgentAdapter",
    "AgentOutput",
    "AgentPaths",
    "AgentRunner",
    "clean_text",
    "find_binary",
    "is_elf",
    "json_events",
    "read_auth",
    "write_private",
]
