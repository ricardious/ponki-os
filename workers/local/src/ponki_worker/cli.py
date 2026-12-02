"""``ponki`` command line interface (Typer + Rich).

Admin commands read the admin token from ``PONKI_ADMIN_TOKEN`` or prompt for it with
hidden input; it is never accepted as a command-line argument (visible in ``ps`` and shell
history) and never stored. The worker token lives only in the credentials file written by
``ponki worker register``.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import httpx
import typer
from pydantic import SecretStr, ValidationError
from rich.console import Console
from rich.table import Table

from ponki_contracts.jobs import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_PRIORITY,
    MAX_LIST_LIMIT,
    AgentMode,
    ArtifactView,
    JobCreateRequest,
    JobDecisionRequest,
    JobType,
    JobView,
)
from ponki_contracts.lifecycle import JobStatus
from ponki_contracts.workers import WorkerRegisterRequest
from ponki_worker import __version__
from ponki_worker.agents import AgentPaths, agent_problems, build_registry
from ponki_worker.agents.artifacts import verify
from ponki_worker.agents.base import clean_text
from ponki_worker.agents.opencode import OpenCodeAdapter, OpenCodeSettings
from ponki_worker.agents.registry import adapters
from ponki_worker.client import PonkiClient
from ponki_worker.credentials import CredentialStore, WorkerCredentials
from ponki_worker.errors import ApiError, ConfigurationError, PonkiError
from ponki_worker.isolation import AllowlistProxy
from ponki_worker.logs import LogFormat, configure_logging
from ponki_worker.runtime import WorkerRuntime
from ponki_worker.settings import (
    ADMIN_TOKEN_ENV,
    ALLOW_INSECURE_HTTP_ENV,
    API_URL_ENV,
    WorkerConfig,
    admin_token_from_env,
    parse_admin_token,
    resolve_api_url,
    validate_api_url,
)
from ponki_worker.wake import WakeFile

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(name="ponki", help="PonkiOS local worker and admin CLI.", no_args_is_help=True)
worker_app = typer.Typer(help="Register, run and inspect the local worker.", no_args_is_help=True)
jobs_app = typer.Typer(help="Create and inspect jobs (admin).", no_args_is_help=True)
app.add_typer(worker_app, name="worker")
agent_app = typer.Typer(help="Set up and run isolated agents.", no_args_is_help=True)
app.add_typer(jobs_app, name="jobs")
app.add_typer(agent_app, name="agent")


@dataclass
class CliState:
    """Per-invocation settings. Tests inject ``transport`` and ``store``."""

    api_url: str | None = None
    allow_insecure_http: bool = False
    transport: httpx.AsyncBaseTransport | None = None
    store: CredentialStore | None = None
    data_dir: Path | None = None

    def credential_store(self) -> CredentialStore:
        if self.store is None:
            self.store = CredentialStore()
        return self.store

    def agent_paths(self) -> AgentPaths:
        config_dir = self.credential_store().directory
        return AgentPaths(config_dir, self.data_dir) if self.data_dir else AgentPaths(config_dir)

    def client(self, token: SecretStr | None, *, timeout: float = 10.0) -> PonkiClient:
        if self.api_url is None:  # set by the root callback
            raise ConfigurationError("API URL not configured")
        return PonkiClient(self.api_url, token, timeout=timeout, transport=self.transport)


def _state(ctx: typer.Context) -> CliState:
    obj = ctx.find_root().obj
    if not isinstance(obj, CliState):
        raise _abort("internal error: CLI state missing")
    return obj


def _abort(message: str, code: int = 1) -> typer.Exit:
    err_console.print(f"[bold red]error:[/] {message}", markup=True, highlight=False)
    return typer.Exit(code)


def _describe(exc: PonkiError) -> str:
    if isinstance(exc, ApiError):
        rid = f" (request_id={exc.request_id})" if exc.request_id else ""
        return f"API {exc.status_code} {exc.code}: {exc.message}{rid}"
    return str(exc)


def _run[T](coro_fn: Callable[[], Coroutine[Any, Any, T]]) -> T:
    try:
        return asyncio.run(coro_fn())
    except PonkiError as exc:
        raise _abort(_describe(exc)) from None


def _admin_token(*, prompt: bool = True) -> SecretStr | None:
    try:
        token = admin_token_from_env()
        if token is None and prompt and sys.stdin.isatty():
            token = parse_admin_token(typer.prompt("Admin token (pka_...)", hide_input=True))
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    if token is None and prompt:
        raise _abort(f"admin token required: set {ADMIN_TOKEN_ENV} or run interactively")
    return token


def _fmt_dt(value: object) -> str:
    return value.isoformat(timespec="seconds") if hasattr(value, "isoformat") else "—"


@app.callback()
def main(
    ctx: typer.Context,
    api_url: Annotated[
        str | None,
        typer.Option("--api-url", envvar=API_URL_ENV, help="PonkiOS API base URL (HTTPS)."),
    ] = None,
    allow_insecure_http: Annotated[
        bool,
        typer.Option(
            "--allow-insecure-http",
            envvar=ALLOW_INSECURE_HTTP_ENV,
            help="Allow plain HTTP to non-loopback hosts (development only).",
        ),
    ] = False,
) -> None:
    state = ctx.obj if isinstance(ctx.obj, CliState) else CliState()
    ctx.obj = state
    state.allow_insecure_http = state.allow_insecure_http or allow_insecure_http
    try:
        state.api_url = resolve_api_url(
            api_url or state.api_url, allow_insecure_http=state.allow_insecure_http
        )
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None


# ---------------------------------------------------------------- ponki status


@app.command()
def status(ctx: typer.Context) -> None:
    """API reachability, server status (if an admin token is set) and local worker."""
    state = _state(ctx)
    admin = _admin_token(prompt=False)

    async def go() -> None:
        async with state.client(None) as public:
            try:
                await public.health()
                console.print(f"[green]●[/] API reachable at {state.api_url}")
            except PonkiError as exc:
                console.print(f"[red]●[/] API unreachable at {state.api_url}: {_describe(exc)}")
                raise typer.Exit(1) from None
        if admin is None:
            console.print(f"[dim]Set {ADMIN_TOKEN_ENV} to see server status.[/]")
        else:
            async with state.client(admin) as client:
                st = await client.status()
            table = Table(title="Server status", show_header=False)
            table.add_row("API version", st.api_version)
            table.add_row("Contracts", st.contracts_version)
            table.add_row("Database", st.database)
            table.add_row("Workers online", str(st.workers_online))
            for name, count in sorted(st.jobs_by_status.items()):
                table.add_row(f"Jobs {name}", str(count))
            table.add_row("Server time", _fmt_dt(st.server_time))
            console.print(table)

    _run(go)
    _print_local_worker(state)


def _print_local_worker(state: CliState) -> WorkerCredentials | None:
    try:
        creds = state.credential_store().load()
    except ConfigurationError as exc:
        console.print(f"[yellow]Local worker:[/] {exc}")
        return None
    if creds is None:
        console.print("[dim]Local worker: not registered (ponki worker register).[/]")
        return None
    expired = " [red](expired)[/]" if creds.is_expired() else ""
    console.print(
        f"Local worker: [bold]{creds.name}[/] {creds.worker_id} · "
        f"capabilities={','.join(c.value for c in creds.capabilities)} · "
        f"token expires {_fmt_dt(creds.token_expires_at)}{expired}"
    )
    return creds


# ---------------------------------------------------------------- ponki worker ...


@worker_app.command("register")
def worker_register(
    ctx: typer.Context,
    name: Annotated[str, typer.Option(help="Worker display name.")],
    token_ttl_days: Annotated[int | None, typer.Option(help="Worker token lifetime.")] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Replace existing local credentials.")
    ] = False,
) -> None:
    """Enroll this PC as a worker (requires the admin token once)."""
    state = _state(ctx)
    store = state.credential_store()
    if store.exists() and not force:
        raise _abort(f"credentials already exist at {store.path}; use --force to replace")
    registry = _run(lambda: build_registry(state.agent_paths()))
    try:
        fields: dict[str, Any] = {"name": name, "capabilities": registry.capabilities()}
        if token_ttl_days is not None:
            fields["token_ttl_days"] = token_ttl_days
        request = WorkerRegisterRequest(**fields)
    except ValidationError as exc:
        raise _abort(f"invalid registration: {exc.errors()[0]['msg']}") from None
    admin = _admin_token()

    async def go() -> WorkerCredentials:
        async with state.client(admin) as client:
            resp = await client.register_worker(request)
        return WorkerCredentials(
            worker_id=resp.worker.id,
            name=resp.worker.name,
            capabilities=resp.worker.capabilities,
            api_url=state.api_url or "",
            token=SecretStr(resp.token),
            token_expires_at=resp.token_expires_at,
        )

    creds = _run(go)
    try:
        store.save(creds)
    except OSError as exc:
        raise _abort(f"could not save credentials: {type(exc).__name__}") from None
    console.print(
        f"[green]✓[/] Registered worker [bold]{creds.name}[/] ({creds.worker_id}); "
        f"credentials saved to {store.path} (mode 0600)."
    )


@worker_app.command("start")
def worker_start(
    ctx: typer.Context,
    concurrency: Annotated[int, typer.Option(min=1, max=32, help="Max parallel jobs.")] = 1,
    poll_min: Annotated[float, typer.Option(min=0.1, help="Min idle poll (s).")] = 5.0,
    poll_max: Annotated[float, typer.Option(min=0.1, max=300, help="Max idle poll (s).")] = 60.0,
    job_timeout: Annotated[float, typer.Option(min=0.1, help="Per-job timeout (s).")] = 300.0,
    eco: Annotated[
        bool, typer.Option("--eco/--no-eco", help="Poll every 30 min after 10 idle minutes.")
    ] = True,
    max_jobs: Annotated[
        int | None, typer.Option(min=1, help="Exit after this many jobs (default: run forever).")
    ] = None,
    log_format: Annotated[str, typer.Option(help="json or console.")] = "json",
    log_level: Annotated[str, typer.Option(help="DEBUG, INFO, WARNING, ERROR.")] = "INFO",
) -> None:
    """Run the worker loop until Ctrl-C / SIGTERM."""
    state = _state(ctx)
    if log_format not in ("json", "console"):
        raise _abort("--log-format must be json or console")
    try:
        creds = state.credential_store().load()
        if creds is None:
            raise ConfigurationError("worker not registered; run: ponki worker register")
        # Token pinning: never send the worker token to a different API than it was issued by.
        issued_for = validate_api_url(creds.api_url, allow_insecure_http=True)
        if issued_for != state.api_url:
            raise ConfigurationError(
                f"credentials were issued for {issued_for}, not {state.api_url}; "
                "register again for this API"
            )
        config = WorkerConfig(
            max_concurrency=concurrency,
            poll_min_seconds=min(poll_min, poll_max),
            poll_max_seconds=poll_max,
            eco=eco,
            job_timeout_seconds=job_timeout,
            agent_version=f"ponki-worker/{__version__}",
        )
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    fmt: LogFormat = "console" if log_format == "console" else "json"
    configure_logging(fmt, log_level)

    async def go() -> None:
        async with state.client(creds.token, timeout=config.request_timeout_seconds) as client:
            runtime = WorkerRuntime(
                client,
                creds,
                registry=await build_registry(state.agent_paths(), wanted=creds.capabilities),
                config=config,
                wake_file=WakeFile(state.credential_store().directory),
            )
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                with suppress(NotImplementedError, RuntimeError):
                    loop.add_signal_handler(sig, runtime.request_stop)
            await runtime.run(max_jobs=max_jobs)

    _run(go)


def _poke(state: CliState) -> None:
    WakeFile(state.credential_store().directory).touch()


@worker_app.command("poke")
def worker_poke(ctx: typer.Context) -> None:
    """Ask the worker running on this PC to check for jobs now (leaves eco mode)."""
    try:
        _poke(_state(ctx))
    except OSError as exc:
        raise _abort(f"could not signal the worker: {type(exc).__name__}") from None
    console.print("[green]✓[/] If a worker is running on this PC it will check for jobs now.")


@worker_app.command("status")
def worker_status(ctx: typer.Context) -> None:
    """Local credentials and, with an admin token, the server's view of this worker."""
    state = _state(ctx)
    creds = _print_local_worker(state)
    admin = _admin_token(prompt=False)
    if creds is None or admin is None:
        if admin is None:
            console.print(f"[dim]Set {ADMIN_TOKEN_ENV} to see online status.[/]")
        return

    async def go() -> None:
        async with state.client(admin) as client:
            workers = await client.list_workers()
        match = next((w for w in workers.items if w.id == creds.worker_id), None)
        if match is None:
            console.print("[yellow]This worker is unknown to the API (deleted?).[/]")
            raise typer.Exit(1)
        online = "[green]online[/]" if match.online else "[red]offline[/]"
        enabled = "enabled" if match.enabled else "[red]disabled[/]"
        console.print(
            f"Server: {online}, {enabled}, last heartbeat {_fmt_dt(match.last_heartbeat)}"
        )

    _run(go)


# ---------------------------------------------------------------- ponki jobs ...


def _job_table(items: list[JobView]) -> Table:
    table = Table(title="Jobs")
    for col in ("ID", "Type", "Status", "Attempts", "Priority", "Created"):
        table.add_column(col)
    for job in items:
        table.add_row(
            str(job.id),
            job.type.value,
            job.status.value,
            f"{job.attempts}/{job.max_attempts}",
            str(job.priority),
            _fmt_dt(job.created_at),
        )
    return table


def _print_job(job: JobView, as_json: bool) -> None:
    if as_json:
        console.print_json(job.model_dump_json())
        return
    table = Table(title=f"Job {job.id}", show_header=False)
    table.add_row("Type", job.type.value)
    table.add_row("Status", job.status.value)
    table.add_row("Attempts", f"{job.attempts}/{job.max_attempts}")
    table.add_row("Priority", str(job.priority))
    table.add_row("Payload", json.dumps(job.payload, ensure_ascii=False))
    table.add_row("Result", json.dumps(job.result, ensure_ascii=False) if job.result else "—")
    if job.error:
        table.add_row("Error", f"{job.error.code}: {job.error.message}")
    table.add_row("Worker", str(job.assigned_worker_id or "—"))
    table.add_row("Created", _fmt_dt(job.created_at))
    table.add_row("Completed", _fmt_dt(job.completed_at))
    # Payload/result are untrusted data: print without Rich markup interpretation.
    console.print(table, markup=False)


@jobs_app.command("create")
def jobs_create(
    ctx: typer.Context,
    message: Annotated[str, typer.Option("--message", "-m", help="Echo message.")],
    priority: Annotated[int, typer.Option(min=0, max=100)] = DEFAULT_PRIORITY,
    max_attempts: Annotated[int, typer.Option(min=1, max=10)] = DEFAULT_MAX_ATTEMPTS,
    idempotency_key: Annotated[str | None, typer.Option(help="Safe-retry key.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print raw JSON.")] = False,
) -> None:
    """Create an echo job. For agents use: ponki agent run."""
    state = _state(ctx)
    try:
        request = JobCreateRequest(
            type=JobType.ECHO,
            payload={"message": message},
            priority=priority,
            max_attempts=max_attempts,
            idempotency_key=idempotency_key,
        )
    except ValidationError as exc:
        raise _abort(f"invalid job: {exc.errors()[0]['msg']}") from None
    _submit(state, request, as_json)


def _submit(state: CliState, request: JobCreateRequest, as_json: bool) -> None:
    admin = _admin_token()

    async def go() -> JobView:
        async with state.client(admin) as client:
            return await client.create_job(request)

    job = _run(go)
    if state.credential_store().exists():
        with suppress(OSError):  # best effort: the job is already queued
            _poke(state)
    if not as_json:
        console.print(f"[green]✓[/] Created job {job.id}")
    _print_job(job, as_json)


@jobs_app.command("list")
def jobs_list(
    ctx: typer.Context,
    status_filter: Annotated[JobStatus | None, typer.Option("--status")] = None,
    limit: Annotated[int, typer.Option(min=1, max=MAX_LIST_LIMIT)] = DEFAULT_LIST_LIMIT,
    cursor: Annotated[str | None, typer.Option(help="Cursor from a previous page.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print raw JSON.")] = False,
) -> None:
    """List jobs, newest first."""
    state = _state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.list_jobs(status=status_filter, limit=limit, cursor=cursor)

    page = _run(go)
    if as_json:
        console.print_json(page.model_dump_json())
        return
    console.print(_job_table(page.items))
    if page.next_cursor:
        console.print(f"[dim]More: --cursor {page.next_cursor}[/]", highlight=False)


@jobs_app.command("show")
def jobs_show(
    ctx: typer.Context,
    job_id: Annotated[UUID, typer.Argument(help="Job UUID.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print raw JSON.")] = False,
) -> None:
    """Show one job with its result or error."""
    state = _state(ctx)
    admin = _admin_token()

    async def go() -> JobView:
        async with state.client(admin) as client:
            return await client.get_job(job_id)

    _print_job(_run(go), as_json)


@jobs_app.command("cancel")
def jobs_cancel(
    ctx: typer.Context,
    job_id: Annotated[UUID, typer.Argument(help="Job UUID.")],
    reason: Annotated[str | None, typer.Option(help="Recorded with the job.")] = None,
) -> None:
    """Cancel a queued, running or waiting job."""
    state = _state(ctx)
    admin = _admin_token()

    async def go() -> JobView:
        async with state.client(admin) as client:
            return await client.cancel_job(job_id, reason)

    console.print(f"Job {job_id}: {_run(go).status.value}")


def _review(state: CliState, job: JobView, files: list[ArtifactView]) -> None:
    """Show exactly what a decision covers. Everything here was produced by an agent."""
    summary = (job.result or {}).get("summary") or json.dumps(job.result, ensure_ascii=False)
    console.print(f"Job {job.id} · {job.type.value} · {job.status.value}")
    console.print(clean_text(str(summary)), markup=False, highlight=False)
    if not files:
        return
    directory = state.agent_paths().artifacts / str(job.id)
    table = Table(title="Artifacts")
    for col in ("Name", "Bytes", "SHA-256", "On this PC"):
        table.add_column(col)
    for item in files:
        local = "ok" if verify(directory, item.name, item.sha256) else "MISSING OR CHANGED"
        table.add_row(item.name, str(item.size_bytes), item.sha256[:16], local)
    console.print(table, markup=False)
    console.print(str(directory), markup=False)


async def _load_review(
    state: CliState, admin: SecretStr | None, job_id: UUID
) -> tuple[JobView, list[ArtifactView]]:
    async with state.client(admin) as client:
        job = await client.get_job(job_id)
        files = (await client.list_artifacts(job_id)).items
    return job, files


@jobs_app.command("artifacts")
def jobs_artifacts(
    ctx: typer.Context, job_id: Annotated[UUID, typer.Argument(help="Job UUID.")]
) -> None:
    """Show an agent's summary and files, checking the local copies."""
    state = _state(ctx)
    admin = _admin_token()
    _review(state, *_run(lambda: _load_review(state, admin, job_id)))


def _decide(ctx: typer.Context, job_id: UUID, note: str | None, *, approve: bool) -> None:
    state = _state(ctx)
    admin = _admin_token()
    job, files = _run(lambda: _load_review(state, admin, job_id))
    if job.status is not JobStatus.WAITING_APPROVAL or job.result_sha256 is None:
        raise _abort(f"job is {job.status.value}, not waiting for approval")
    _review(state, job, files)
    if not typer.confirm("Approve this result?" if approve else "Reject this result?"):
        raise typer.Exit(1)
    # Bound to the version just shown: if it changed meanwhile the API answers 409.
    request = JobDecisionRequest(subject_sha256=job.result_sha256, note=note)

    async def go() -> JobView:
        async with state.client(admin) as client:
            return await client.decide_job(job_id, request, approve=approve)

    console.print(f"Job {job_id}: {_run(go).status.value}")


Note = Annotated[str | None, typer.Option(help="Recorded with the decision.")]


@jobs_app.command("approve")
def jobs_approve(
    ctx: typer.Context,
    job_id: Annotated[UUID, typer.Argument(help="Job UUID.")],
    note: Note = None,
) -> None:
    """Review and approve an agent's result."""
    _decide(ctx, job_id, note, approve=True)


@jobs_app.command("reject")
def jobs_reject(
    ctx: typer.Context,
    job_id: Annotated[UUID, typer.Argument(help="Job UUID.")],
    note: Note = None,
) -> None:
    """Review and reject an agent's result."""
    _decide(ctx, job_id, note, approve=False)


# ---------------------------------------------------------------- ponki agent ...


class AgentName(StrEnum):
    CODEX = "codex"
    OPENCODE = "opencode"


@agent_app.command("status")
def agent_status(ctx: typer.Context) -> None:
    """Whether each agent can run on this PC. Never calls a model."""
    state = _state(ctx)
    for name, problem in _run(lambda: agent_problems(state.agent_paths())).items():
        console.print(f"{name}: {problem or 'ready'}", markup=False)


@agent_app.command("login")
def agent_login(ctx: typer.Context, name: AgentName) -> None:
    """Open a session used only by PonkiOS (your personal one is not touched)."""
    adapter = next(a for a in adapters(_state(ctx).agent_paths()) if a.name == name.value)
    argv, extra = adapter.login_command()
    try:
        done = subprocess.run(argv, env=os.environ | extra, check=False)  # noqa: S603
    except OSError:
        raise _abort(f"{name.value} is not installed") from None
    if done.returncode != 0 or not adapter.auth_file.exists():
        raise _abort("login did not finish")
    adapter.auth_file.chmod(0o600)
    console.print(f"[green]✓[/] {name.value} session saved for PonkiOS.")


@agent_app.command("configure-opencode")
def agent_configure_opencode(
    ctx: typer.Context,
    model: Annotated[str, typer.Option(help="provider/model, as in: opencode models")],
    host: Annotated[list[str], typer.Option(help="Provider API host allowed. Repeatable.")],
) -> None:
    """Choose OpenCode's model and the only hosts it may reach."""
    try:
        settings = OpenCodeSettings(model=model, allowed_hosts=frozenset(host))
        AllowlistProxy(settings.allowed_hosts)  # same validation as at run time
    except ValueError:
        raise _abort("use provider/model and exact host names such as api.example.com") from None
    OpenCodeAdapter(_state(ctx).agent_paths()).save_settings(settings)
    console.print("[green]✓[/] OpenCode settings saved.")


@agent_app.command("run")
def agent_run(
    ctx: typer.Context,
    name: AgentName,
    prompt: Annotated[str, typer.Option("--prompt", "-p", help="Use - to read stdin.")],
    write: Annotated[
        bool, typer.Option("--write", help="Let it create files in an empty workspace.")
    ] = False,
    timeout: Annotated[int, typer.Option(min=60, max=3600, help="Seconds.")] = 900,
    approval: Annotated[
        bool, typer.Option("--approval/--no-approval", help="Wait for your decision at the end.")
    ] = True,
    as_json: Annotated[bool, typer.Option("--json", help="Print raw JSON.")] = False,
) -> None:
    """Queue an agent job. It uses your subscription; the prompt is stored by the API."""
    try:
        request = JobCreateRequest(
            type=JobType(f"agent_{name.value}"),
            payload={
                "prompt": sys.stdin.read() if prompt == "-" else prompt,
                "mode": (AgentMode.WORKSPACE_WRITE if write else AgentMode.READ_ONLY).value,
                "timeout_seconds": timeout,
                "requires_approval": approval,
            },
        )
    except ValidationError as exc:
        raise _abort(f"invalid job: {exc.errors()[0]['msg'].splitlines()[0]}") from None
    _submit(_state(ctx), request, as_json)


if __name__ == "__main__":  # pragma: no cover
    app()
