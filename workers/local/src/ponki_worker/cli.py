"""``ponki`` command line interface (Typer + Rich).

Admin commands read the admin token from ``PONKI_ADMIN_TOKEN`` or prompt for it with
hidden input; it is never accepted as a command-line argument (visible in ``ps`` and shell
history) and never stored. The worker token lives only in the credentials file written by
``ponki worker register``.
"""

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unicodedata
import webbrowser
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import httpx
import typer
from pydantic import SecretStr, ValidationError
from rich.console import Console
from rich.table import Table
from rich.text import Text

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
from ponki_contracts.sessions import (
    LOGIN_CODE_TTL_MINUTES,
    LoginCodeResponse,
    format_login_code,
)
from ponki_contracts.workers import WorkerRegisterRequest
from ponki_worker import __version__
from ponki_worker.academic import (
    DEFAULT_SITE,
    AcademicSession,
    Course,
    MoodleClient,
    SessionStore,
    Snapshot,
    SnapshotStore,
    collect_changes,
    download_materials,
    login_url,
    new_passport,
    parse_launch_link,
    synchronize,
)
from ponki_worker.academic.alerts import (
    LOCAL,
    AlertStore,
    Pending,
    active_notices,
    covered_by_uedi,
    format_changes,
    format_reminders,
    format_summary,
    is_quiet,
    iso_week,
    plan_due,
    practice_reminder_due,
    reminders,
    still_pending,
    summary_due,
    utcnow,
)
from ponki_worker.academic.autosubmit import (
    STUDY_GUIDE_FILENAME,
    AutoDraftStore,
    AutoSubmitConfig,
    AutoSubmitConfigStore,
    AutoSubmitCoordinator,
    AutoSubmitNotificationInbox,
    AutoSubmitTelegramController,
    TickSummary,
    WriterFactory,
    execute_draft_submission,
    format_study_guide_telegram,
    read_brief,
    refresh_assignments,
)
from ponki_worker.academic.handson import HandsOnState, HandsOnStore, Watch, format_found, scan
from ponki_worker.academic.submit import (
    Journal,
    MoodleWriter,
    Outcome,
    Plan,
    plan,
    read_files,
    read_text,
    submit,
)
from ponki_worker.academic.submit import writer as submit_writer
from ponki_worker.academic.sync import plain
from ponki_worker.academic.writing import change_style
from ponki_worker.access import DashboardAccess, PairingStore, dashboard_url, login_link
from ponki_worker.agents import AgentPaths, agent_problems, build_registry
from ponki_worker.agents.antigravity import MODEL_ID, AntigravityAdapter
from ponki_worker.agents.artifacts import verify
from ponki_worker.agents.base import AgentOutput, AgentRunner, clean_text, write_private
from ponki_worker.agents.menu import COMMANDS, ChatMenu
from ponki_worker.agents.opencode import OpenCodeAdapter, OpenCodeSettings
from ponki_worker.agents.registry import adapters
from ponki_worker.approvals import ApprovalInbox, Approver, load_admin_token, save_admin_token
from ponki_worker.bot import Bot, BotStore
from ponki_worker.classes.attend import supervise, wait_for_start
from ponki_worker.classes.calendar import Access, AccessStore, store_reading
from ponki_worker.classes.calendar import download as download_calendar
from ponki_worker.classes.calendar import read as read_calendar
from ponki_worker.classes.calendar import refresh as refresh_calendar
from ponki_worker.classes.drive import Rclone
from ponki_worker.classes.live import (
    DEFAULT_PORT,
    MIN_NEW_WORDS,
    LiveClass,
    LiveReporter,
    Receiver,
    follow,
    live_id,
    load_token,
)
from ponki_worker.classes.live import save as save_live
from ponki_worker.classes.notices import (
    Notice,
    NoticeStore,
    class_day,
    course_of,
    notices_prompt,
    parse_notices,
    parse_phrases,
)
from ponki_worker.classes.notices import describe as describe_notice
from ponki_worker.classes.notices import format_detected as format_detected_notices
from ponki_worker.classes.partial import open_drive
from ponki_worker.classes.phrases import PhraseStore, pattern
from ponki_worker.classes.schedule import GRACE, LINK, Schedule, ScheduleStore, Slot
from ponki_worker.classes.schedule import describe as describe_slot
from ponki_worker.classes.setup import SetupPage, extension_folder, guide
from ponki_worker.classes.transcript import (
    ClassStore,
    Transcript,
    fetch,
    is_recording,
    recorded_at,
    title_of,
    to_document,
)
from ponki_worker.classes.watch import WatchStore, look, messages
from ponki_worker.client import PonkiClient
from ponki_worker.credentials import CredentialStore, WorkerCredentials
from ponki_worker.dashboard import (
    DEFAULT_BRIDGE_PORT,
    DashboardBridgeServer,
    LocalAcademicData,
    load_bridge_token,
    resolve_origins,
)
from ponki_worker.errors import ApiError, ConfigurationError, PonkiError
from ponki_worker.handlers import HandlerFailedError
from ponki_worker.integrations.moodle.session import MoodleTargetStore
from ponki_worker.isolation import AllowlistProxy
from ponki_worker.logs import LogFormat, configure_logging
from ponki_worker.notes import (
    COURSE_MAP,
    BuildReport,
    CourseKnowledge,
    Document,
    Draft,
    NoteCourse,
    NotesStore,
    UpcomingDate,
    build_practice_prompt,
    build_prompt,
    format_weekly_plan,
    known_concepts,
    merge,
    parse_draft,
    read_pdf,
    scan_course,
    split,
    write_course_map,
    write_notes,
)
from ponki_worker.ops import create_backup, restore_backup, run_doctor, verify_backup
from ponki_worker.quizzes.autoquiz import (
    AutoQuizCoordinator,
    AutoQuizStore,
    AutoQuizTelegramController,
    QuizTickSummary,
)
from ponki_worker.quizzes.cli import quiz_app
from ponki_worker.quizzes.dispatcher import make_api_sync_callback
from ponki_worker.quizzes.practice import (
    QuizPracticeService,
    QuizPracticeTelegramController,
    format_practice_reminder,
)
from ponki_worker.quizzes.telegram_control import (
    QuizApiBridge,
    QuizNotificationInbox,
    QuizTelegramController,
)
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
from ponki_worker.study import summary_line
from ponki_worker.telegram import TelegramSender, load_config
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
bot_app = typer.Typer(help="Your Telegram bot (ADR-0015).", no_args_is_help=True)
app.add_typer(bot_app, name="bot")
academic_app = typer.Typer(
    help="Read your Moodle courses. Data stays on this PC.", no_args_is_help=True
)
autosubmit_app = typer.Typer(
    help="Auto-draft, study guide, and T-10min fallback submission (ADR-0028).",
    no_args_is_help=True,
)
academic_app.add_typer(autosubmit_app, name="autosubmit")
app.add_typer(academic_app, name="academic")
notes_app = typer.Typer(help="Linked study notes for Obsidian.", no_args_is_help=True)
app.add_typer(notes_app, name="notes")
classes_app = typer.Typer(
    help="Class recordings shared on Drive: their Meet transcripts (ADR-0018).",
    no_args_is_help=True,
)
app.add_typer(classes_app, name="classes")
dashboard_app = typer.Typer(
    help="Read-only local bridge on 127.0.0.1 for the web dashboard (ADR-0025).",
    no_args_is_help=True,
)
app.add_typer(dashboard_app, name="dashboard")
backup_app = typer.Typer(
    help="Verified backups of local data (~/.local/share/ponki). Never copies secrets.",
    no_args_is_help=True,
)
app.add_typer(backup_app, name="backup")
app.add_typer(quiz_app, name="quiz")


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

    def resolved_api_url(self) -> str:
        # Resolve once, on first network use. Offline commands need no readable worker file.
        if self.api_url is None:
            self.api_url = resolve_api_url(
                store=self.credential_store(), allow_insecure_http=self.allow_insecure_http
            )
        return self.api_url

    def client(self, token: SecretStr | None, *, timeout: float = 10.0) -> PonkiClient:
        return PonkiClient(
            self.resolved_api_url(), token, timeout=timeout, transport=self.transport
        )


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
        if override := api_url or state.api_url:
            state.api_url = validate_api_url(
                override, allow_insecure_http=state.allow_insecure_http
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
    quizzes: Annotated[
        bool,
        typer.Option("--quizzes", help="Enable quiz_moodle capability even before adding targets."),
    ] = False,
) -> None:
    """Enroll this PC as a worker (requires the admin token once)."""
    state = _state(ctx)
    store = state.credential_store()
    if store.exists() and not force:
        raise _abort(f"credentials already exist at {store.path}; use --force to replace")
    paths = state.agent_paths()
    has_targets = bool(MoodleTargetStore(paths.config_dir).list())
    registry = _run(lambda: build_registry(paths, include_quizzes=quizzes or has_targets))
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
            api_url=state.resolved_api_url(),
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
        if issued_for != state.resolved_api_url():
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
        paths = state.agent_paths()
        notif_inbox = QuizNotificationInbox(paths.data_dir)

        async def notify_quiz(kind: str, payload: dict[str, Any]) -> None:
            notif_inbox.push(kind, payload)

        async with state.client(creds.token, timeout=config.request_timeout_seconds) as client:

            async def report_target_status(slug: str, conn_status: Any, detail: str | None) -> None:
                from ponki_contracts.quizzes import QuizTargetStatusUpdateRequest

                with suppress(PonkiError):
                    await client.worker_update_quiz_target_status(
                        slug,
                        QuizTargetStatusUpdateRequest(
                            connection_status=conn_status,
                            status_detail=detail,
                        ),
                    )

            runtime = WorkerRuntime(
                client,
                creds,
                registry=await build_registry(
                    paths,
                    wanted=creds.capabilities,
                    quiz_sync_fn=make_api_sync_callback(client.worker_sync_quiz),
                    quiz_notify_fn=notify_quiz,
                    quiz_target_status_fn=report_target_status,
                ),
                config=config,
                wake_file=WakeFile(state.credential_store().directory),
                on_outcome=ApprovalInbox(paths.data_dir).record,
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
    ANTIGRAVITY = "antigravity"
    CODEX = "codex"
    OPENCODE = "opencode"


def _primary_agent(paths: AgentPaths) -> AgentName:
    path = paths.config_dir / "agents" / "primary"
    return AgentName(path.read_text().strip()) if path.exists() else AgentName.OPENCODE


@agent_app.command("menu")
def agent_menu(ctx: typer.Context) -> None:
    """Choose the Telegram chat provider, model, effort or inspect usage."""
    paths = _state(ctx).agent_paths()
    menu = ChatMenu(paths)
    while True:
        console.print("IA del chat · 1 Proveedor · 2 Modelo · 3 Esfuerzo · 4 Consumo · 0 Salir")
        index = typer.prompt("Opción", type=int, default=0)
        if index == 0:
            return
        if index not in range(1, 5):
            continue
        command = COMMANDS[index - 1]
        screen = menu.screen(command)
        console.print(screen.text, markup=False, highlight=False)
        if command == "usage":
            state = BotStore(paths.data_dir).load()
            console.print(state.usage(utcnow()))
        if not screen.options:
            continue
        for n, option in enumerate(screen.options, 1):
            console.print(f"{n} · {option}", markup=False)
        value = typer.prompt("Número o identificador (0 para volver)", default="0")
        if value == "0":
            continue
        if value.isdecimal():
            if not 1 <= int(value) <= len(screen.options):
                continue
            value = screen.options[int(value) - 1]
        console.print(menu.screen(command, value).text, markup=False, highlight=False)


@agent_app.command("primary")
def agent_primary(ctx: typer.Context, name: AgentName) -> None:
    """Choose the local agent for chat, notes and classes."""
    paths = _state(ctx).agent_paths()
    if problem := _run(lambda: agent_problems(paths))[name.value]:
        raise _abort(problem)
    write_private(paths.config_dir / "agents" / "primary", name.value.encode())
    console.print(f"Primary agent: {name.value}")


@agent_app.command("antigravity")
def agent_antigravity(
    ctx: typer.Context,
    action: Annotated[str, typer.Argument(help="models, usage or select")],
    model: str | None = None,
) -> None:
    """List models, check quota or select a local Antigravity model."""
    paths = _state(ctx).agent_paths()
    adapter = AntigravityAdapter(paths)
    if action not in ("models", "usage", "select"):
        raise _abort("expected models, usage or select")
    if action == "select":
        if not model or not MODEL_ID.fullmatch(model):
            raise _abort("provide a valid --model from the models list")
        paths.session("antigravity").mkdir(mode=0o700, parents=True, exist_ok=True)
        write_private(paths.session("antigravity") / "model", model.encode())
        return
    if problem := adapter.problem():
        raise _abort(problem)
    binary = adapter.binary()
    if binary is None:
        raise _abort("agy not installed")
    done = subprocess.run(  # noqa: S603
        [str(binary), action],
        cwd=paths.session("antigravity"),
        env=adapter.environment(),
        check=False,
    )
    if done.returncode:
        raise _abort("Antigravity query failed")


@agent_app.command("status")
def agent_status(ctx: typer.Context) -> None:
    """Whether each agent can run on this PC. Never calls a model."""
    state = _state(ctx)
    console.print(f"Primary agent: {_primary_agent(state.agent_paths()).value}")
    for name, problem in _run(lambda: agent_problems(state.agent_paths())).items():
        console.print(f"{name}: {problem or 'ready'}", markup=False)


@agent_app.command("login")
def agent_login(ctx: typer.Context, name: AgentName) -> None:
    """Open a session used only by PonkiOS (your personal one is not touched)."""
    adapter = next(a for a in adapters(_state(ctx).agent_paths()) if a.name == name.value)
    if isinstance(adapter, OpenCodeAdapter) and not adapter.settings():
        raise _abort("run ponki agent configure-opencode before logging in")
    argv, extra = adapter.login_command()
    try:
        isolated = name in (AgentName.ANTIGRAVITY, AgentName.OPENCODE)
        done = subprocess.run(  # noqa: S603
            argv,
            env=extra if isolated else os.environ | extra,
            cwd=extra["HOME"] if isolated else None,
            check=False,
        )
    except OSError:
        raise _abort(f"{name.value} is not installed") from None
    if done.returncode == 0 and isinstance(adapter, OpenCodeAdapter) and not adapter.save_login():
        raise _abort("could not save the OpenCode integration")
    if done.returncode != 0:
        raise _abort("login did not finish")
    auth = adapter.auth_file
    if auth.is_symlink() or not auth.is_file():
        raise _abort(f"{name.value} exited successfully but no private session file was found")
    auth.chmod(0o600)
    if name is AgentName.ANTIGRAVITY:
        agent_primary(ctx, name)
    console.print(f"[green]✓[/] {name.value} session saved for PonkiOS.")


@agent_app.command("configure-opencode")
def agent_configure_opencode(
    ctx: typer.Context,
    model: Annotated[str, typer.Option(help="provider/model, as in: opencode models")],
    host: Annotated[list[str], typer.Option(help="Provider API host allowed. Repeatable.")],
    variant: Annotated[
        str | None,
        typer.Option(help="Reasoning effort, e.g. max for DeepSeek."),
    ] = None,
) -> None:
    """Choose OpenCode's model and the only hosts it may reach."""
    try:
        settings = OpenCodeSettings(model=model, allowed_hosts=frozenset(host), variant=variant)
        AllowlistProxy(settings.allowed_hosts)  # same validation as at run time
    except ValueError:
        raise _abort(
            "use provider/model, exact host names such as api.example.com "
            "and a lowercase variant such as low"
        ) from None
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


# ---------------------------------------------------------------- ponki academic ...


def _academic_stores(state: CliState) -> tuple[SessionStore, SnapshotStore]:
    paths = state.agent_paths()
    return SessionStore(paths.config_dir), SnapshotStore(paths.data_dir)


def _snapshot(state: CliState) -> Snapshot:
    try:
        snapshot = _academic_stores(state)[1].load()
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    if snapshot is None:
        raise _abort("nothing synchronized yet; run: ponki academic sync")
    return snapshot


def _local(value: datetime | None) -> str:
    return value.astimezone().strftime("%Y-%m-%d %H:%M") if value else "—"


@academic_app.command("login")
def academic_login(
    ctx: typer.Context,
    site: Annotated[str, typer.Option(help="Moodle base URL.")] = DEFAULT_SITE,
) -> None:
    """Log in with your own browser; PonkiOS never sees your password."""
    state = _state(ctx)
    try:
        site = validate_api_url(site)
        passport = new_passport()
        console.print("1. Open this address in your browser and log in:")
        console.print(login_url(site, passport), markup=False, soft_wrap=True)
        console.print(
            "2. On the final page, right-click the link that opens the app and copy its address.\n"
            "3. Paste it here (hidden). It works like a password: do not share it."
        )
        link = typer.prompt("Link", hide_input=True)
        token = parse_launch_link(link, site=site, passport=passport)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None

    async def go() -> AcademicSession:
        async with MoodleClient(site, token, transport=state.transport) as client:
            info = await client.call("core_webservice_get_site_info")
        try:
            return AcademicSession(site=site, user_id=info["userid"], token=token)
        except (KeyError, TypeError, ValidationError):
            raise ConfigurationError("unexpected answer from Moodle") from None

    session = _run(go)
    try:
        _academic_stores(state)[0].save(session)
    except OSError as exc:
        raise _abort(f"could not save the session: {type(exc).__name__}") from None
    console.print("[green]✓[/] Academic session saved on this PC (mode 0600).")


@academic_app.command("sync")
def academic_sync(
    ctx: typer.Context,
    include_finished: Annotated[
        bool, typer.Option("--all", help="Also read courses that already ended.")
    ] = False,
    notify: Annotated[
        bool, typer.Option("--notify", help="Send the changes to Telegram (ADR-0014).")
    ] = False,
) -> None:
    """Read courses, assignments, grades and the list of materials. The first run is slow."""
    state = _state(ctx)
    sessions, store = _academic_stores(state)

    async def go() -> tuple[Snapshot | None, Snapshot]:
        session, old = sessions.load(), store.load_all()
        async with MoodleClient(session.site, session.token, transport=state.transport) as client:
            new = await synchronize(
                client,
                session.user_id,
                old,
                include_finished=include_finished,
                visibility=store.visibility(),
                progress=lambda text: console.print(text, markup=False, highlight=False),
            )
        store.save(new)
        return old, new

    old, new = _run(go)
    prefs = store.visibility()
    active = prefs.active(new)
    structured = collect_changes(prefs.active(old) if old else None, active)
    if not include_finished:
        new = active
    for change in structured:
        console.print(f"• {change.to_english()}", markup=False, highlight=False)
    for warning in new.warnings:
        console.print(f"! {warning}", markup=False, highlight=False)
    console.print(
        f"{len(new.courses)} courses, {sum(len(c.assignments) for c in new.courses)} assignments, "
        f"{sum(len(c.materials) for c in new.courses)} files listed."
    )
    message = format_changes(structured, new.warnings, html=True)
    if notify and message:
        # The snapshot is already saved: a failed message must not fail the synchronization.
        try:
            _telegram(state).send_now(message, html=True)
            console.print("Changes sent to Telegram.")
        except PonkiError as exc:
            err_console.print(f"! Telegram: {_describe(exc)}", markup=False, highlight=False)


class _Telegram:
    def __init__(self, sender: TelegramSender) -> None:
        self.sender = sender

    def send_now(
        self, text: str, *, html: bool = False, reply_markup: dict[str, Any] | None = None
    ) -> None:
        asyncio.run(
            self.sender.send(text, silent=is_quiet(utcnow()), html=html, reply_markup=reply_markup)
        )


def _telegram(state: CliState) -> _Telegram:
    config = load_config(state.agent_paths().config_dir)
    if config is None:
        raise ConfigurationError("Telegram is not configured on this PC (see ADR-0014)")
    return _Telegram(TelegramSender(config, transport=state.transport))


@academic_app.command("alerts")
def academic_alerts(
    ctx: typer.Context,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the messages; send and record nothing.")
    ] = False,
    summary: Annotated[bool, typer.Option("--summary", help="Send the daily summary now.")] = False,
    weekly_plan: Annotated[
        bool, typer.Option("--plan", help="Send the weekly study plan now (ADR-0023).")
    ] = False,
    practice: Annotated[
        bool,
        typer.Option(
            "--practice", help="Send the nightly practice reminder now if any are pending."
        ),
    ] = False,
) -> None:
    """Telegram reminders, daily summary, Sunday plan and nightly practice.

    Work only the owner can do is announced when it appears and reminded from 3 days before.
    """
    state = _state(ctx)
    paths = state.agent_paths()
    sessions, _ = _academic_stores(state)
    store = AlertStore(paths.data_dir)
    snapshot, alert_state, now = _snapshot(state), store.load(), utcnow()
    notices = _notices(state)
    hands_on_store = HandsOnStore(paths.data_dir)

    async def look() -> dict[int, Watch]:
        """Recognise new assignments PonkiOS cannot finish. Without a session: next time."""
        try:
            session = sessions.load()
        except PonkiError:
            return {}
        async with MoodleClient(session.site, session.token, transport=state.transport) as c:
            return await scan(snapshot, hands_on_store.load(), now, partial(read_brief, c))

    fresh = {} if dry_run else _run(look)
    watched = HandsOnState(watches=hands_on_store.load().watches | fresh).active()
    due = reminders(snapshot, alert_state, now, notices, watched)

    async def check() -> list[bool | None]:
        if not any(item.kind == "assign" for _, item in due):
            return [None] * len(due)
        try:
            session = sessions.load()
        except PonkiError:
            return [None] * len(due)
        async with MoodleClient(session.site, session.token, transport=state.transport) as c:
            return [
                await still_pending(c, item.id) if item.kind == "assign" else None
                for _, item in due
            ]

    live = _run(check)
    keys = [key for key, _ in due]
    items: list[tuple[Pending, bool | None]] = [
        (item, ok) for (_, item), ok in zip(due, live, strict=True) if ok is not False
    ]
    as_html = not dry_run
    messages = [format_reminders(items, now, hands_on=watched, html=as_html)] if items else []
    if found := format_found(snapshot, fresh, now, html=as_html):
        messages.insert(0, found)
    send_summary = summary or summary_due(alert_state, now)
    if send_summary:
        daily = format_summary(snapshot, now, notices=notices, html=as_html)
        try:
            study = summary_line(
                paths.data_dir, _notes_store(state), snapshot, notices, now, html=as_html
            )
        except PonkiError:
            study = ""  # the reminders matter more
        messages.append(f"{daily}\n\n{study}" if study else daily)
    send_plan = weekly_plan or plan_due(alert_state, now)
    if send_plan:
        messages.append(
            format_weekly_plan(
                snapshot, now, notices=notices, store=_notes_store(state), html=as_html
            )
        )
    practice_svc = QuizPracticeService(paths.data_dir, notes_store=_notes_store(state))
    pending_practices = practice_svc.pending_worksheets()
    reminder_hour = practice_svc.practice_store.load().nightly_reminder_hour
    send_practice = bool(pending_practices) and (
        practice or practice_reminder_due(alert_state, now, hour=reminder_hour)
    )
    if send_practice:
        messages.append(format_practice_reminder(pending_practices, html=as_html))
    if dry_run:
        for text in messages:
            console.print(text, markup=False, highlight=False)
            console.print()
        console.print("Dry run: nothing was sent." if messages else "Nothing to send.")
        return
    if messages:
        try:
            telegram = _telegram(state)
            for text in messages:
                telegram.send_now(text, html=True)
        except PonkiError as exc:
            raise _abort(_describe(exc)) from None
    alert_state.reminded |= dict.fromkeys(keys, now)  # submitted ones are settled too
    if send_summary:
        alert_state.summary_day = now.astimezone().date()
    if send_plan:
        alert_state.plan_week = iso_week(now)
    if send_practice:
        alert_state.practice_reminder_day = now.astimezone(LOCAL).date()
    store.save(alert_state, now)
    if fresh:
        current = hands_on_store.load()  # the bot may have changed it meanwhile
        for key, watch in fresh.items():
            if old := current.watches.get(key):
                watch = watch.model_copy(
                    update={"silenced": old.silenced, "own": old.own, "done": old.done}
                )
            current.watches[key] = watch
        hands_on_store.save(current)
    extras = [
        *(("the summary",) if send_summary else ()),
        *(("the weekly plan",) if send_plan else ()),
        *(("the nightly practice reminder",) if send_practice else ()),
    ]
    tail = f" and {' and '.join(extras)}" if extras else ""
    console.print(f"{len(items)} reminder(s){tail} sent.")


@academic_app.command("courses")
def academic_courses(ctx: typer.Context) -> None:
    """List synchronized courses and their IDs."""
    table = Table(title="Courses")
    for col in ("ID", "Course", "Assignments", "Files"):
        table.add_column(col)
    for c in _snapshot(_state(ctx)).courses:
        table.add_row(str(c.id), Text(c.name), str(len(c.assignments)), str(len(c.materials)))
    console.print(table)


@academic_app.command("style-sample")
def academic_style_sample(
    ctx: typer.Context,
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
) -> None:
    """Preview writing patterns from one owner-selected Markdown, text or PDF file locally."""
    path = _state(ctx).agent_paths().config_dir / "writing_profile.json"
    try:
        if not file.is_file() or file.suffix.lower() not in {".md", ".txt", ".pdf"}:
            raise _abort("Choose a Markdown, text or PDF file.")
        if file.suffix.lower() == ".pdf":
            sample = "\n\n".join(read_pdf(file).pages)
        else:
            with file.open(encoding="utf-8") as stream:
                sample = stream.read(100_001)
        if len(sample) > 100_000:
            raise _abort("Choose a sample of at most 100000 characters.")
        message = change_style(path, "aprender", sample)
    except (OSError, ValueError, ConfigurationError):
        raise _abort("Cannot read this sample or save the writing profile.") from None
    console.print(message, markup=False)


@academic_app.command("tasks")
def academic_tasks(
    ctx: typer.Context,
    everything: Annotated[bool, typer.Option("--all", help="Include submitted and old.")] = False,
) -> None:
    """Assignments by due date, as of the last synchronization."""
    snapshot = _snapshot(_state(ctx))
    now = datetime.now(UTC)
    rows = [(c, a) for c in snapshot.courses for a in c.assignments]
    if not everything:
        # Without a cut-off date Moodle still accepts late work, so recent ones stay listed.
        rows = [
            (c, a)
            for c, a in rows
            if a.status != "submitted"
            and (a.due is None or (a.cutoff or a.due + timedelta(days=30)) >= now)
        ]
    rows.sort(key=lambda row: (row[1].due is None, row[1].due or now))
    table = Table(title=f"Assignments ({_local(snapshot.taken_at)})")
    for col in ("Due", "Course", "Assignment", "Status", "ID"):
        table.add_column(col)
    for course, task in rows:
        row = (_local(task.due), Text(course.name), Text(task.name), Text(task.status))
        table.add_row(*row, str(task.id))
    console.print(table)


@academic_app.command("upcoming")
def academic_upcoming(ctx: typer.Context) -> None:
    """Pending activities of the Moodle dashboard, including quizzes and forums."""
    snapshot = _snapshot(_state(ctx))
    if snapshot.events is None:
        raise _abort("the dashboard was not read yet; run: ponki academic sync")
    table = Table(title=f"Dashboard ({_local(snapshot.taken_at)})")
    for col in ("Date", "Course", "Activity", "Type"):
        table.add_column(col)
    for e in sorted(snapshot.events, key=lambda event: event.when):
        late = " (overdue)" if e.when < datetime.now(UTC) else ""
        table.add_row(_local(e.when) + late, Text(e.course), Text(e.name), Text(e.module))
    console.print(table)


@academic_app.command("grades")
def academic_grades(ctx: typer.Context, course_id: int) -> None:
    """Your grades in one course, as of the last synchronization."""
    course = _course(_snapshot(_state(ctx)), course_id)
    table = Table(title=Text(course.name))
    for col in ("Item", "Grade", "Maximum", "Feedback"):
        table.add_column(col)
    for g in course.grades:
        maximum = "—" if g.maximum is None else f"{g.maximum:g}"
        table.add_row(Text(g.name), Text(g.grade), maximum, Text(g.feedback))
    console.print(table)


def _course(snapshot: Snapshot, course_id: int) -> Course:
    course = next((c for c in snapshot.courses if c.id == course_id), None)
    if course is None:
        raise _abort("unknown course; see: ponki academic courses")
    return course


@academic_app.command("download")
def academic_download(ctx: typer.Context, course_id: int) -> None:
    """Download one course's files that are missing or changed."""
    state = _state(ctx)
    sessions, store = _academic_stores(state)
    course = _course(_snapshot(state), course_id)

    async def go() -> tuple[int, int, list[str]]:
        session = sessions.load()
        async with MoodleClient(session.site, session.token, transport=state.transport) as client:
            return await download_materials(client, course, store.materials)

    downloaded, current, problems = _run(go)
    for problem in problems:
        console.print(f"! {problem}", markup=False, highlight=False)
    console.print(f"{downloaded} downloaded, {current} up to date, {len(problems)} failed.")
    console.print(str(store.materials), markup=False)
    if problems:
        raise typer.Exit(1)


@academic_app.command("submit")
def academic_submit(
    ctx: typer.Context,
    assignment_id: Annotated[int, typer.Argument(help="ID from: ponki academic tasks")],
    files: Annotated[list[Path] | None, typer.Argument(help="Files to submit.")] = None,
    check: Annotated[
        bool, typer.Option("--check", help="Only show what would happen; changes nothing.")
    ] = False,
    resolve: Annotated[
        bool, typer.Option("--resolve", help="After checking an uncertain submission in Moodle.")
    ] = False,
    text_file: Annotated[
        Path | None,
        typer.Option("--text", help="UTF-8 file for the online text (replaces the current one)."),
    ] = None,
) -> None:
    """Submit files to an assignment, once you confirm."""
    state = _state(ctx)
    sessions = _academic_stores(state)[0]
    journal = Journal(state.agent_paths().data_dir)
    if resolve:
        if journal.blocking(assignment_id) is None:
            raise _abort("nothing to resolve for this assignment")
        typer.confirm("Did you check this submission in Moodle?", abort=True)
        journal.resolve(assignment_id)
        console.print("Unblocked.")
        return
    owner = next(
        (c for c in _snapshot(state).courses if any(a.id == assignment_id for a in c.assignments)),
        None,
    )
    if owner is None:
        raise _abort("unknown assignment; run: ponki academic sync, then see: tasks")
    if (blocked := journal.blocking(assignment_id)) is not None:
        raise _abort(
            f"an earlier attempt ended {blocked.get('outcome') or 'unfinished'}: check it in "
            "Moodle, then run this command with --resolve"
        )
    try:
        local = read_files(files or [])
        text = read_text(text_file) if text_file else None
        session = sessions.load()
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None

    async def prepare() -> Plan:
        async with submit_writer(session.site, session.token, transport=state.transport) as c:
            return await plan(c, owner.id, assignment_id, local, text)

    current = _run(prepare)
    table = Table(title="Submission", show_header=False)
    table.add_row("Course", Text(current.course))
    table.add_row("Assignment", Text(current.name))
    table.add_row("Due", _local(current.due))
    table.add_row("Status now", Text(current.status))
    for f in current.files:
        table.add_row(Text(f.name), f"{len(f.data)} bytes · SHA-256 {f.sha256[:16]}")
    if current.text is not None:
        words = len(plain(current.text).split())
        table.add_row("Online text", f"{'new' if current.new_text else 'kept'}, {words} words")
    console.print(table)
    for notice in current.notices:
        console.print(f"! {notice}", markup=False, highlight=False)
    if current.statement:
        console.print("Submission statement:", style="bold")
        console.print(current.statement, markup=False, highlight=False)
    if current.problems:
        for problem in current.problems:
            console.print(f"✗ {problem}", markup=False, highlight=False)
        raise _abort("PonkiOS will not submit this")
    if check:
        if current.statement:
            console.print("You will be asked to accept this statement.")
        console.print("Check only: nothing was sent.")
        return
    accepted = False
    if current.statement:
        reply = typer.prompt("Type 'accept' to accept it as yourself", default="")
        if reply.strip().lower() != "accept":
            raise _abort("statement not accepted; nothing was sent")
        accepted = True
    answer = typer.prompt(f"Type {assignment_id} to submit exactly this", default="")
    if answer.strip() != str(assignment_id):
        raise _abort("not confirmed; nothing was sent")

    async def send() -> tuple[Outcome, str]:
        async with submit_writer(session.site, session.token, transport=state.transport) as c:
            return await submit(c, current, journal, accepted=accepted)

    outcome, why = _run(send)
    colour = {Outcome.CONFIRMED: "green", Outcome.NOT_SENT: "yellow"}.get(outcome, "red")
    console.print(f"[bold {colour}]{outcome.value}[/] {why}", highlight=False)
    if outcome is not Outcome.CONFIRMED:
        raise typer.Exit(1)


@academic_app.command("logout")
def academic_logout(ctx: typer.Context) -> None:
    """Forget the session on this PC. The token stays valid in Moodle until it expires."""
    _academic_stores(_state(ctx))[0].delete()
    console.print("Local session removed. To revoke it, reset your security keys in Moodle.")


@academic_app.command("purge")
def academic_purge(ctx: typer.Context) -> None:
    """Delete every synchronized academic file from this PC."""
    directory = _academic_stores(_state(ctx))[1].directory
    if not directory.exists():
        console.print("Nothing to delete.")
        return
    typer.confirm(f"Delete {directory} and all its contents?", abort=True)
    try:
        shutil.rmtree(directory)
    except OSError as exc:
        raise _abort(f"could not delete everything: {type(exc).__name__}") from None
    console.print("Academic data deleted.")


def _autosubmit_stores(
    state: CliState,
) -> tuple[AutoSubmitConfigStore, AutoDraftStore, Journal, AutoSubmitNotificationInbox]:
    paths = state.agent_paths()
    return (
        AutoSubmitConfigStore(paths.config_dir),
        AutoDraftStore(paths.data_dir),
        Journal(paths.data_dir),
        AutoSubmitNotificationInbox(paths.data_dir),
    )


def _autosubmit_writer_factory(state: CliState) -> WriterFactory:
    sessions = _academic_stores(state)[0]

    @asynccontextmanager
    async def factory() -> AsyncIterator[MoodleWriter]:
        session = sessions.load()
        async with submit_writer(session.site, session.token, transport=state.transport) as client:
            yield client

    return factory


def _autosubmit_telegram(state: CliState) -> AutoSubmitTelegramController:
    config_store, draft_store, journal, inbox = _autosubmit_stores(state)
    return AutoSubmitTelegramController(
        config_store=config_store,
        draft_store=draft_store,
        journal=journal,
        writer_factory=_autosubmit_writer_factory(state),
        inbox=inbox,
    )


def _autoquiz_telegram(state: CliState) -> AutoQuizTelegramController:
    paths = state.agent_paths()
    config_store = _autosubmit_stores(state)[0]
    sessions = _academic_stores(state)[0]

    @asynccontextmanager
    async def client_factory() -> AsyncIterator[tuple[MoodleClient, int, str]]:
        session = sessions.load()
        async with MoodleClient(session.site, session.token, transport=state.transport) as client:
            yield client, session.user_id, session.site

    return AutoQuizTelegramController(
        config_dir=paths.config_dir,
        config_store=config_store,
        quiz_store=AutoQuizStore(paths.data_dir),
        client_factory=client_factory,
    )


def _parse_active_hours(raw: str) -> tuple[int, int] | None:
    cleaned = raw.strip().lower()
    if cleaned in ("off", "none", "all", "24/7"):
        return None
    if "-" not in cleaned:
        raise ConfigurationError("active hours must be 'START-END' (e.g. '8-19') or 'off'")
    left, right = cleaned.split("-", 1)
    try:
        start, end = int(left), int(right)
    except ValueError:
        raise ConfigurationError("active hours must be integers like '8-19'") from None
    return (start, end)


@autosubmit_app.command("status")
def academic_autosubmit_status(ctx: typer.Context) -> None:
    """Show local ADR-0028 configuration and pending/recent auto-drafts."""
    state = _state(ctx)
    config_store, draft_store, _, _ = _autosubmit_stores(state)
    try:
        config = config_store.load()
        draft_state = draft_store.load()
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None

    table = Table(title="Auto-Submit (ADR-0028)", show_header=False)
    table.add_row("Enabled", "[green]yes[/]" if config.enabled else "[yellow]no[/]")
    table.add_row("Config file", str(config_store.path))
    table.add_row("Agent", f"{config.agent} (timeout {config.timeout_seconds}s)")
    table.add_row("Rule A (margin)", f"<= {config.margin_minutes} min before due")
    table.add_row(
        "Rule B (short window)",
        f"initial window <= {config.short_window_minutes} min, "
        f"grace >= {config.short_window_grace_minutes} min",
    )
    table.add_row("Fallback submission", f"T - {config.fallback_minutes} min")
    table.add_row(
        "Submission statement",
        "pre-accepted (auto)" if config.accept_submission_statement else "manual only",
    )
    table.add_row("Upload Moodle draft", "yes" if config.upload_moodle_draft else "no")
    table.add_row("Save study guide to Obsidian", "yes" if config.save_to_obsidian else "no")
    table.add_row(
        "Auto-quiz fallback",
        "[green]yes[/]" if config.auto_quiz_enabled else "[yellow]no[/]",
    )
    table.add_row("Quiz target", config.quiz_target or "(auto-match site)")
    table.add_row("Minimum quiz lead", f"T - {config.quiz_fallback_minutes} min")
    table.add_row("Allow courses", ", ".join(config.allow_courses) or "(all)")
    table.add_row("Deny courses", ", ".join(config.deny_courses) or "(none)")
    hours = (
        f"{config.active_hours[0]:02d}:00-{config.active_hours[1]:02d}:00 local"
        if config.active_hours
        else "24/7"
    )
    table.add_row("Active hours", hours)
    console.print(table)

    if draft_state.drafts:
        drafts_table = Table(title="Auto-Drafts")
        for col in ("Code", "Status", "Course", "Assignment", "Due", "Fallback", "Deliverable"):
            drafts_table.add_column(col)
        for rec in sorted(draft_state.drafts.values(), key=lambda r: r.updated_at, reverse=True):
            deliverable = ", ".join(rec.deliverable_files) or (rec.online_text_file or "—")
            drafts_table.add_row(
                rec.code,
                rec.status,
                Text(rec.course),
                Text(rec.name),
                _local(rec.due),
                "manual" if rec.chat_version else _local(rec.fallback_at),
                Text(deliverable),
            )
        console.print(drafts_table)
    else:
        console.print("No auto-drafts recorded yet.")

    quiz_state = AutoQuizStore(state.agent_paths().data_dir).load()
    if quiz_state.quizzes:
        qtable = Table(title="Auto-Quizzes")
        for col in ("Code", "Status", "Course", "Quiz", "Closes", "Fallback", "Result"):
            qtable.add_column(col)
        for qrec in sorted(quiz_state.quizzes.values(), key=lambda r: r.updated_at, reverse=True):
            qtable.add_row(
                qrec.code,
                qrec.status,
                Text(qrec.course),
                Text(qrec.name),
                _local(qrec.timeclose),
                _local(qrec.fallback_at),
                Text(qrec.detail or "—"),
            )
        console.print(qtable)


@autosubmit_app.command("enable")
def academic_autosubmit_enable(
    ctx: typer.Context,
    agent: Annotated[
        AgentName | None,
        typer.Option("--agent", help="Isolated local agent (antigravity, codex or opencode)."),
    ] = None,
    timeout: Annotated[
        int | None, typer.Option("--timeout", min=60, max=1800, help="Agent timeout in seconds.")
    ] = None,
    margin: Annotated[
        int | None,
        typer.Option("--margin", min=15, max=720, help="Rule A: draft margin before due (min)."),
    ] = None,
    short_window: Annotated[
        int | None,
        typer.Option(
            "--short-window", min=20, max=720, help="Rule B: short initial window threshold (min)."
        ),
    ] = None,
    grace: Annotated[
        int | None,
        typer.Option("--grace", min=1, max=120, help="Rule B: grace wait before drafting (min)."),
    ] = None,
    fallback: Annotated[
        int | None,
        typer.Option("--fallback", min=2, max=60, help="Submit fallback T-N minutes before due."),
    ] = None,
    accept_statement: Annotated[
        bool | None,
        typer.Option(
            "--accept-statement/--no-accept-statement",
            help="Pre-authorize Moodle's submission statement checkbox.",
        ),
    ] = None,
    upload_draft: Annotated[
        bool | None,
        typer.Option(
            "--upload-draft/--no-upload-draft",
            help="Upload non-final Moodle draft when the assignment supports drafts.",
        ),
    ] = None,
    obsidian: Annotated[
        bool | None,
        typer.Option(
            "--obsidian/--no-obsidian",
            help="Also write the learning study guide to Obsidian Propuestas/.",
        ),
    ] = None,
    auto_quiz: Annotated[
        bool | None,
        typer.Option(
            "--auto-quiz/--no-auto-quiz",
            help="Also watch & run duration-aware fallback for open quizzes (ADR-0028).",
        ),
    ] = None,
    quiz_target: Annotated[
        str | None,
        typer.Option(
            "--quiz-target",
            help="Target slug from `ponki quiz connections` (default: auto-match site).",
        ),
    ] = None,
    quiz_fallback: Annotated[
        int | None,
        typer.Option(
            "--quiz-fallback",
            min=2,
            max=60,
            help="Minimum quiz lead in minutes. Timed quizzes reserve duration plus 5 min.",
        ),
    ] = None,
    allow_course: Annotated[
        list[str] | None,
        typer.Option("--allow-course", help="Allow only matching course ID/name (repeatable)."),
    ] = None,
    deny_course: Annotated[
        list[str] | None,
        typer.Option("--deny-course", help="Exclude matching course ID/name (repeatable)."),
    ] = None,
    clear_filters: Annotated[
        bool, typer.Option("--clear-filters", help="Clear allow/deny course filters.")
    ] = False,
    hours: Annotated[
        str | None,
        typer.Option("--hours", help="Active local hours 'START-END' (e.g. '8-19') or 'off'."),
    ] = None,
) -> None:
    """Explicitly pre-authorize local auto-drafts and T-10min fallback submission (ADR-0028)."""
    state = _state(ctx)
    config_store = _autosubmit_stores(state)[0]
    try:
        current = config_store.load()
        data = current.model_dump()
        data["enabled"] = True
        if agent is not None:
            data["agent"] = agent.value
        if timeout is not None:
            data["timeout_seconds"] = timeout
        if margin is not None:
            data["margin_minutes"] = margin
        if short_window is not None:
            data["short_window_minutes"] = short_window
        if grace is not None:
            data["short_window_grace_minutes"] = grace
        if fallback is not None:
            data["fallback_minutes"] = fallback
        if accept_statement is not None:
            data["accept_submission_statement"] = accept_statement
        if upload_draft is not None:
            data["upload_moodle_draft"] = upload_draft
        if obsidian is not None:
            data["save_to_obsidian"] = obsidian
        if auto_quiz is not None:
            data["auto_quiz_enabled"] = auto_quiz
        if quiz_target is not None:
            data["quiz_target"] = quiz_target.strip() or None
        if quiz_fallback is not None:
            data["quiz_fallback_minutes"] = quiz_fallback
        if clear_filters:
            data["allow_courses"] = []
            data["deny_courses"] = []
        if allow_course is not None:
            data["allow_courses"] = list(allow_course)
        if deny_course is not None:
            data["deny_courses"] = list(deny_course)
        if hours is not None:
            data["active_hours"] = _parse_active_hours(hours)
        updated = AutoSubmitConfig.model_validate(data)
        config_store.save(updated)
    except (ConfigurationError, ValidationError) as exc:
        raise _abort(str(exc)) from None
    console.print(
        f"[green]✓[/] Auto-submit enabled ({updated.agent}, margin {updated.margin_minutes}m, "
        f"short window {updated.short_window_minutes}m after {updated.short_window_grace_minutes}m"
        f", fallback T-{updated.fallback_minutes}m)."
    )
    console.print(f"Saved (0600): {config_store.path}", markup=False)


@autosubmit_app.command("disable")
def academic_autosubmit_disable(ctx: typer.Context) -> None:
    """Disable auto-drafts and automatic T-10min fallback submissions immediately."""
    config_store = _autosubmit_stores(_state(ctx))[0]
    try:
        current = config_store.load()
        config_store.save(current.model_copy(update={"enabled": False}))
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print("[yellow]✓[/] Auto-submit disabled. No drafts or fallbacks will run.")


@autosubmit_app.command("run")
def academic_autosubmit_run(
    ctx: typer.Context,
    quizzes_only: Annotated[
        bool, typer.Option("--quizzes-only", help="Check quizzes only.")
    ] = False,
    assignments_only: Annotated[
        bool, typer.Option("--assignments-only", help="Check assignments only.")
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Show what would trigger without calling AI or Moodle."),
    ] = False,
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh/--no-refresh",
            help="Run a lightweight 1-call Moodle assignment refresh before checking rules.",
        ),
    ] = True,
    notify: Annotated[
        bool,
        typer.Option(
            "--notify",
            help="Send Telegram notifications directly (else queue for ponki bot serve).",
        ),
    ] = False,
) -> None:
    """Check assignment and quiz windows (ADR-0028)."""
    if quizzes_only and assignments_only:
        raise _abort("Choose only one scope.")
    if quizzes_only:
        refresh = False
    state = _state(ctx)
    paths = state.agent_paths()
    config_store, draft_store, journal, inbox = _autosubmit_stores(state)
    sessions, snapshot_store = _academic_stores(state)
    try:
        config = config_store.load()
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None

    if not config.enabled:
        console.print(
            "Auto-submit is disabled (enable with: ponki academic autosubmit enable).",
            markup=False,
        )
        return

    if quizzes_only and not config.auto_quiz_enabled:
        return
    snapshot = _snapshot(state)
    notes_store = _notes_store(state) if config.save_to_obsidian else None
    coordinator = AutoSubmitCoordinator(
        config_store=config_store,
        draft_store=draft_store,
        journal=journal,
        inbox=inbox,
        notes_store=notes_store,
    )
    quiz_coordinator = AutoQuizCoordinator(
        config_dir=paths.config_dir,
        config_store=config_store,
        quiz_store=AutoQuizStore(paths.data_dir),
        inbox=inbox,
    )

    sender: TelegramSender | None = None
    if notify and not dry_run:
        tg_config = load_config(paths.config_dir)
        if tg_config is not None:
            sender = TelegramSender(tg_config, transport=state.transport)

    async def run_agent(
        prompt: str,
        timeout_seconds: int,
        *,
        images: list[tuple[str, bytes]] | None = None,
    ) -> AgentOutput:
        adapter = next(a for a in adapters(paths) if a.name == config.agent)
        if problem := (await agent_problems(paths))[adapter.name]:
            raise ConfigurationError(f"{adapter.name}: {problem}")
        return await AgentRunner(adapter, paths).run_local(
            prompt, timeout_seconds=timeout_seconds, images=images
        )

    async def go() -> tuple[TickSummary, QuizTickSummary]:
        nonlocal snapshot
        if dry_run and not refresh:
            assign_res = (
                TickSummary()
                if quizzes_only
                else await coordinator.tick(snapshot=snapshot, dry_run=True)
            )
            quiz_res = (
                QuizTickSummary()
                if assignments_only
                else await quiz_coordinator.tick(snapshot=snapshot, dry_run=True)
            )
            return assign_res, quiz_res
        session = sessions.load()
        async with submit_writer(session.site, session.token, transport=state.transport) as client:
            if refresh:
                snapshot = await refresh_assignments(client, snapshot, now=utcnow())
                if not dry_run:
                    snapshot_store.save_assignments(snapshot)
            assign_res = (
                TickSummary()
                if quizzes_only
                else await coordinator.tick(
                    client=client,
                    snapshot=snapshot,
                    run_agent=run_agent,
                    dry_run=dry_run,
                    sender=sender,
                )
            )
            quiz_res = (
                QuizTickSummary()
                if assignments_only
                else await quiz_coordinator.tick(
                    client=client,
                    user_id=session.user_id,
                    snapshot=snapshot,
                    site_url=session.site,
                    dry_run=dry_run,
                    sender=sender,
                )
            )
            return assign_res, quiz_res

    summary, qsummary = _run(go)
    if dry_run:
        combined = [*summary.would_trigger, *qsummary.would_trigger]
        if not combined:
            console.print("Dry run: nothing would trigger now.")
            return
        for aid, title, reason in combined:
            console.print(f"[dry-run] {reason}: #{aid} {title}", markup=False, highlight=False)
        return

    for rec in summary.drafted:
        console.print(
            f"[green]drafted[/] {rec.code} #{rec.assignment_id} {rec.name}", highlight=False
        )
    for rec in summary.submitted_fallback:
        console.print(
            f"[green]submitted (fallback)[/] {rec.code} #{rec.assignment_id} {rec.name}",
            highlight=False,
        )
    for rec in summary.aborted:
        console.print(
            f"[yellow]aborted[/] #{rec.assignment_id} {rec.name}: {rec.detail}", highlight=False
        )
    for rec in summary.rejected:
        console.print(
            f"[yellow]rejected[/] #{rec.assignment_id} {rec.name}: {rec.detail}", highlight=False
        )
    for qrec in qsummary.scheduled:
        console.print(
            f"[cyan]quiz scheduled[/] {qrec.code} cmid={qrec.cmid} {qrec.name}", highlight=False
        )
    for qrec in qsummary.executed_fallback:
        console.print(
            f"[green]quiz completed (fallback)[/] {qrec.code} cmid={qrec.cmid} {qrec.name}",
            highlight=False,
        )
    for qrec in qsummary.aborted:
        console.print(
            f"[yellow]quiz aborted[/] cmid={qrec.cmid} {qrec.name}: {qrec.detail}", highlight=False
        )
    for qrec in qsummary.rejected:
        console.print(
            f"[yellow]quiz rejected[/] cmid={qrec.cmid} {qrec.name}: {qrec.detail}", highlight=False
        )
    all_failed = [*summary.failed, *qsummary.failed]
    for err in all_failed:
        err_console.print(f"! {err}", markup=False, highlight=False)
    if not (
        summary.drafted
        or summary.submitted_fallback
        or summary.aborted
        or summary.rejected
        or qsummary.scheduled
        or qsummary.executed_fallback
        or qsummary.aborted
        or qsummary.rejected
        or all_failed
    ):
        console.print("Nothing due for auto-draft, quiz fallback, or submission.")
    if all_failed:
        raise typer.Exit(1)


@autosubmit_app.command("review")
def academic_autosubmit_review(
    ctx: typer.Context,
    code: Annotated[str, typer.Argument(help="8-char draft code or assignment ID.")],
) -> None:
    """Read the learning study guide for an auto-drafted assignment."""
    draft_store = _autosubmit_stores(_state(ctx))[1]
    draft_state = draft_store.load()
    rec = draft_store.find_by_code(draft_state, code)
    if rec is None:
        raise _abort(f"unknown draft code: {code}")
    guide_path = draft_store.files_for(rec) / STUDY_GUIDE_FILENAME
    if guide_path.is_file():
        console.print(guide_path.read_text(encoding="utf-8"), markup=False, highlight=False)
    else:
        console.print(format_study_guide_telegram(rec, html=False), markup=False, highlight=False)


@autosubmit_app.command("cancel")
def academic_autosubmit_cancel(
    ctx: typer.Context,
    code: Annotated[str, typer.Argument(help="8-char draft code or assignment ID.")],
) -> None:
    """Cancel scheduled T-10min fallback submission for a draft."""
    draft_store = _autosubmit_stores(_state(ctx))[1]
    draft_state = draft_store.load()
    rec = draft_store.find_by_code(draft_state, code)
    if rec is None:
        raise _abort(f"unknown draft code: {code}")
    if rec.status != "draft_ready":
        raise _abort(f"draft {rec.code} is already {rec.status}")
    draft_state.drafts[str(rec.assignment_id)] = rec.model_copy(
        update={
            "status": "cancelled",
            "updated_at": utcnow(),
            "detail": "Cancelled via CLI",
        }
    )
    draft_store.save(draft_state)
    console.print(f"[yellow]✓[/] Cancelled fallback for {rec.code} ({rec.name}).", highlight=False)


@autosubmit_app.command("submit")
def academic_autosubmit_submit(
    ctx: typer.Context,
    code: Annotated[str, typer.Argument(help="8-char draft code or assignment ID.")],
) -> None:
    """Submit a prepared auto-draft to Moodle right now (verified by SHA-256)."""
    state = _state(ctx)
    config_store, draft_store, journal, _ = _autosubmit_stores(state)
    config = config_store.load()
    draft_state = draft_store.load()
    rec = draft_store.find_by_code(draft_state, code)
    if rec is None:
        raise _abort(f"unknown draft code: {code}")
    if rec.status != "draft_ready":
        raise _abort(f"draft {rec.code} is already {rec.status}")
    if rec.group:
        raise _abort("Group drafts are local only. Submit in Moodle.")
    if rec.chat_version and (rec.code != code.lower() or rec.statement):
        raise _abort("Use /entregar with the current full code in the private Telegram chat.")
    writer_factory = _autosubmit_writer_factory(state)

    async def go() -> Any:
        async with writer_factory() as client:
            return await execute_draft_submission(
                client,
                draft_store,
                journal,
                rec,
                mode="manual",
                accept_statement=config.accept_submission_statement,
            )

    done = _run(go)
    draft_state.drafts[str(rec.assignment_id)] = done.model_copy(update={"notified_final": True})
    draft_store.save(draft_state)
    console.print(f"{done.status} ({done.outcome or '-'}): {done.detail}", highlight=False)
    if done.status != "submitted_manual":
        raise typer.Exit(1)


# ---------------------------------------------------------------- ponki notes ...


def _notes_store(state: CliState) -> NotesStore:
    paths = state.agent_paths()
    return NotesStore(paths.config_dir, paths.data_dir)


@notes_app.command("configure")
def notes_configure(
    ctx: typer.Context,
    vault: Annotated[Path, typer.Option(help="Folder opened as a vault in Obsidian.")],
) -> None:
    """Choose the vault. Existing notes are not moved."""
    _notes_store(_state(ctx)).configure(vault.expanduser().absolute())
    console.print("[green]✓[/] Vault saved.")


@notes_app.command("build")
def notes_build(
    ctx: typer.Context,
    course_id: Annotated[int, typer.Argument(help="See: ponki academic courses")],
    pdf: Annotated[Path, typer.Argument(help="Course notes with text.")],
    agent: Annotated[AgentName | None, typer.Option(help="Who reads the PDF.")] = None,
    map_name: Annotated[str, typer.Option("--map", help="For example, an exam.")] = "Curso",
    reuse: Annotated[
        bool, typer.Option("--reuse", help="Use the saved answer for this PDF: no model call.")
    ] = False,
    practice: Annotated[
        bool, typer.Option("--practice", help="Only new questions and exercises.")
    ] = False,
) -> None:
    """Turn one PDF into linked draft notes. Sends its text to the agent's provider."""
    state = _state(ctx)
    try:
        document = read_pdf(pdf)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    _build_notes(
        state,
        course_id,
        document,
        agent or _primary_agent(state.agent_paths()),
        map_name,
        reuse=reuse,
        practice=practice,
    )


def _build_notes(
    state: CliState,
    course_id: int,
    document: Document,
    agent: AgentName,
    map_name: str,
    *,
    reuse: bool,
    practice: bool,
) -> None:
    store = _notes_store(state)
    snapshot = _snapshot(state)
    found = _course(snapshot, course_id)
    course = NoteCourse(found.id, found.name)
    unit = "parts" if document.is_transcript else "pages"
    try:
        console.print(f"{document.name}: {len(document.pages)} {unit}", markup=False)
        if poor := document.poor_pages:
            parts = ", ".join(document.where(n) for n in poor)
            console.print(f"! Parts with almost no text: {parts}", markup=False)
        console.print(f"Vault: {store.vault}", markup=False)
        if practice:
            round_ = store.practice_rounds(document) + (not reuse)
            draft = _practice(state, store, course, document, agent, round_, reuse=reuse)
        else:
            round_ = 0
            draft = _first_build(state, store, course, document, agent, reuse=reuse)
        report = write_notes(store, course, document, draft, map_name, round_, include_map=False)
        write_course_map(
            store, course, map_name, snapshot=snapshot, notices=_notices(state), report=report
        )
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    except OSError as exc:
        raise _abort(f"could not write the notes: {type(exc).__name__}") from None
    for label, items in (
        ("created", report.created),
        ("updated", report.updated),
        ("proposed (you changed the original, or it has another source)", report.proposed),
        ("skipped", report.skipped),
        ("rejected", draft.rejected),
    ):
        if items:
            console.print(f"{label}: {len(items)}", markup=False)
            for item in items:
                console.print(f"  {clean_text(item)}", markup=False, highlight=False)
    source = "class" if document.is_transcript else "PDF"
    console.print(
        f"Quotes found in the {source}: {report.verified}; not found: {report.unverified}."
    )
    console.print("Found quotes do not prove the explanations: review every draft.")


@notes_app.command("class")
def notes_class(
    ctx: typer.Context,
    course_id: Annotated[int, typer.Argument(help="See: ponki academic courses")],
    ref: Annotated[
        str, typer.Argument(help="Number from 'classes list' or a live-… id (classes live).")
    ],
    agent: Annotated[AgentName | None, typer.Option(help="Who reads the class.")] = None,
    map_name: Annotated[str, typer.Option("--map", help="For example, an exam.")] = "Curso",
    reuse: Annotated[
        bool, typer.Option("--reuse", help="Use the saved answer for this class: no model call.")
    ] = False,
    practice: Annotated[
        bool, typer.Option("--practice", help="Only new questions and exercises.")
    ] = False,
) -> None:
    """Turn one class's Meet transcript into linked draft notes. Sends it to the agent."""
    state = _state(ctx)
    try:
        transcript = _saved_class(state, ref)
        document = to_document(transcript)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    _build_notes(
        state,
        course_id,
        document,
        agent or _primary_agent(state.agent_paths()),
        map_name,
        reuse=reuse,
        practice=practice,
    )


def _countdown(when: datetime, now: datetime) -> str:
    hours = max(0, int((when - now).total_seconds() // 3600))
    if hours < 24:
        return f"en {hours} h"
    days, rem = divmod(hours, 24)
    return f"en {days} d" if rem < 12 else f"en {days} d {rem} h"


def _upcoming_line(item: UpcomingDate, now: datetime) -> str:
    when = (
        _local(item.when) if item.timed else item.when.astimezone().strftime("%Y-%m-%d (sin hora)")
    )
    return f"{when} ({_countdown(item.when, now)}) — {item.kind}: {item.title} ({item.source})"


def _print_knowledge(knowledge: CourseKnowledge, now: datetime) -> None:
    gaps = knowledge.gaps
    console.print(
        f"{knowledge.course.name} · Mapa: {knowledge.map_name}",
        markup=False,
        highlight=False,
    )
    console.print(
        f"Revisados: {len(gaps.reviewed_concepts)}/{len(knowledge.concepts)} conceptos · "
        f"sin verificar: {len(gaps.unverified_concepts)} · "
        f"ejercicios: {len(knowledge.exercises)} · "
        f"preguntas: {gaps.total_questions} · "
        f"fuentes: {len(knowledge.sources)}",
        markup=False,
        highlight=False,
    )
    if knowledge.upcoming:
        console.print("Próximas fechas:", markup=False)
        for item in knowledge.upcoming[:8]:
            console.print(f"  • {_upcoming_line(item, now)}", markup=False, highlight=False)
    if knowledge.concepts:
        scoped = {c.title for c in knowledge.concepts}
        table = Table(title="Orden de estudio")
        for col in ("#", "Concepto", "Estado", "Prerrequisitos", "Fuentes"):
            table.add_column(col)
        for number, concept in enumerate(knowledge.concepts, 1):
            status = concept.estado
            if concept.verificacion == "sin-verificar":
                status += " (sin verificar)"
            reqs = [
                r.removeprefix(f"{knowledge.course.prefix} - ")
                for r in concept.requires
                if r in scoped
            ]
            parts = [
                p.removeprefix(f"{knowledge.course.prefix} - ")
                for p in concept.part_of
                if p in scoped
            ]
            deps = ", ".join([*reqs, *(f"parte de {p}" for p in parts)]) or "—"
            srcs = (
                ", ".join(
                    s.removeprefix(f"{knowledge.course.prefix} - Fuente - ")
                    for s in concept.sources
                )
                or "—"
            )
            table.add_row(str(number), Text(concept.name), Text(status), Text(deps), Text(srcs))
        console.print(table)
    if gaps.needs_attention:
        console.print("Qué falta repasar:", markup=False)
        if gaps.unverified_concepts:
            console.print(
                f"  • Citas sin verificar ({len(gaps.unverified_concepts)}): "
                + ", ".join(gaps.unverified_concepts),
                markup=False,
                highlight=False,
            )
        if gaps.draft_concepts:
            console.print(
                f"  • Borradores sin revisar ({len(gaps.draft_concepts)}): "
                + ", ".join(gaps.draft_concepts),
                markup=False,
                highlight=False,
            )
        if gaps.unpracticed_concepts:
            console.print(
                f"  • Sin ejercicios ni preguntas ({len(gaps.unpracticed_concepts)}): "
                + ", ".join(gaps.unpracticed_concepts),
                markup=False,
                highlight=False,
            )
        if gaps.missing_prerequisites:
            missing = "; ".join(
                f"{name} (en {', '.join(deps)})" for name, deps in gaps.missing_prerequisites
            )
            console.print(
                f"  • Prerrequisitos sin nota ({len(gaps.missing_prerequisites)}): {missing}",
                markup=False,
                highlight=False,
            )
        if gaps.proposals:
            console.print(
                f"  • Propuestas pendientes ({len(gaps.proposals)}): "
                + ", ".join(p.title for p in gaps.proposals),
                markup=False,
                highlight=False,
            )
        if gaps.draft_exercises:
            console.print(
                f"  • Ejercicios en borrador: {len(gaps.draft_exercises)}",
                markup=False,
                highlight=False,
            )
        if gaps.draft_questions:
            console.print(
                f"  • Hojas de preguntas en borrador: {len(gaps.draft_questions)}",
                markup=False,
                highlight=False,
            )
    else:
        console.print("Todo revisado y cubierto por ahora.", markup=False)


@notes_app.command("map")
def notes_map(
    ctx: typer.Context,
    course_id: Annotated[int, typer.Argument(help="See: ponki academic courses")],
    map_name: Annotated[
        str, typer.Option("--map", help="Course-wide ('Curso') or one exam, e.g. 'Primer parcial'.")
    ] = COURSE_MAP,
    check: Annotated[
        bool, typer.Option("--check", help="Show the study map and gaps; write nothing.")
    ] = False,
) -> None:
    """Build or refresh a course's study map: order, sources and review gaps. No model calls."""
    state = _state(ctx)
    store = _notes_store(state)
    snapshot = _snapshot(state)
    found = _course(snapshot, course_id)
    course = NoteCourse(found.id, found.name)
    notices = _notices(state)
    now = utcnow()
    try:
        preview = scan_course(store, course, map_name, snapshot=snapshot, notices=notices, now=now)
        if preview.is_empty:
            console.print(
                f"No notes found for {course.name} (map: {preview.map_name}).",
                markup=False,
                highlight=False,
            )
            if preview.available_maps:
                console.print(
                    "Available maps: " + ", ".join(preview.available_maps),
                    markup=False,
                    highlight=False,
                )
            return
        if check:
            knowledge, report = preview, BuildReport()
        else:
            knowledge, report = write_course_map(
                store, course, map_name, snapshot=snapshot, notices=notices, now=now
            )
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    except OSError as exc:
        raise _abort(f"could not write the map: {type(exc).__name__}") from None
    _print_knowledge(knowledge, now)
    if check:
        console.print("Check only: nothing was written.")
        return
    for label, items in (
        ("created", report.created),
        ("updated", report.updated),
        ("proposed (you changed the original)", report.proposed),
        ("skipped", report.skipped),
    ):
        for item in items:
            console.print(f"{label}: {clean_text(item)}", markup=False, highlight=False)
    if not (report.created or report.updated or report.proposed or report.skipped):
        console.print("Map is already up to date.")


@notes_app.command("status")
def notes_status(
    ctx: typer.Context,
    course_id: Annotated[
        int | None, typer.Argument(help="One course ID, or omit for all courses.")
    ] = None,
    map_name: Annotated[
        str, typer.Option("--map", help="Course-wide ('Curso') or one exam.")
    ] = COURSE_MAP,
) -> None:
    """Read-only overview of study progress and what needs review. No model calls."""
    state = _state(ctx)
    store = _notes_store(state)
    snapshot = _snapshot(state)
    notices = _notices(state)
    now = utcnow()
    try:
        if course_id is not None:
            found = _course(snapshot, course_id)
            course = NoteCourse(found.id, found.name)
            knowledge = scan_course(
                store, course, map_name, snapshot=snapshot, notices=notices, now=now
            )
            if knowledge.is_empty:
                console.print(
                    f"No notes found for {course.name} (map: {knowledge.map_name}).",
                    markup=False,
                    highlight=False,
                )
                if knowledge.available_maps:
                    console.print(
                        "Available maps: " + ", ".join(knowledge.available_maps),
                        markup=False,
                        highlight=False,
                    )
                return
            _print_knowledge(knowledge, now)
            return
        rows = [
            scan_course(
                store,
                NoteCourse(c.id, c.name),
                map_name,
                snapshot=snapshot,
                notices=notices,
                now=now,
            )
            for c in snapshot.courses
        ]
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    with_notes = [item for item in rows if not item.is_empty]
    if not with_notes:
        console.print(f"No study notes in {store.vault} yet.", markup=False)
        return
    table = Table(title=f"Study progress ({map_name})")
    for col in (
        "ID",
        "Course",
        "Reviewed",
        "Unverified",
        "No practice",
        "Proposals",
        "Sources",
        "Next",
    ):
        table.add_column(col)
    for item in with_notes:
        gaps = item.gaps
        next_date = _upcoming_line(item.upcoming[0], now) if item.upcoming else "—"
        table.add_row(
            str(item.course.id),
            Text(item.course.name),
            f"{len(gaps.reviewed_concepts)}/{len(item.concepts)}",
            str(len(gaps.unverified_concepts)),
            str(len(gaps.unpracticed_concepts)),
            str(len(gaps.proposals)),
            str(len(item.sources)),
            Text(next_date),
        )
    console.print(table)


@notes_app.command("plan")
def notes_plan(
    ctx: typer.Context,
    days: Annotated[int, typer.Option(min=1, max=14, help="Days to schedule.")] = 7,
    horizon: Annotated[
        int, typer.Option(min=7, max=60, help="Lookahead days for exams and assignments.")
    ] = 14,
    send: Annotated[
        bool, typer.Option("--send", help="Also send the weekly plan to Telegram.")
    ] = False,
) -> None:
    """Weekly study plan from UEDi, class dates and your vault (ADR-0023). No model calls."""
    state = _state(ctx)
    store = _notes_store(state)
    notices = _notices(state)
    try:
        snapshot = _academic_stores(state)[1].load()
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    if snapshot is None and not notices:
        raise _abort("nothing synchronized yet; run: ponki academic sync")
    now = utcnow()
    try:
        text = format_weekly_plan(
            snapshot,
            now,
            notices=notices,
            store=store,
            days=days,
            horizon_days=horizon,
        )
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print(text, markup=False, highlight=False)
    if send:
        try:
            html_text = format_weekly_plan(
                snapshot,
                now,
                notices=notices,
                store=store,
                days=days,
                horizon_days=horizon,
                html=True,
            )
            _telegram(state).send_now(html_text, html=True)
        except PonkiError as exc:
            raise _abort(_describe(exc)) from None
        console.print("Weekly study plan sent to Telegram.")


def _base_parts(store: NotesStore, document: Document) -> list[tuple[int, Document]]:
    """How the first build was made: whole (older builds, PDFs) or in parts."""
    if store.answer(document) is not None:
        return [(0, document)]
    return split(document)


def _base_draft(store: NotesStore, document: Document) -> Draft | None:
    drafts = []
    for offset, part in _base_parts(store, document):
        if (answer := store.answer(part)) is None:
            return None
        with suppress(ConfigurationError):  # an unusable answer produced no notes to repeat
            drafts.append(parse_draft(answer).shifted(offset))
    return merge(drafts)


def _first_build(
    state: CliState,
    store: NotesStore,
    course: NoteCourse,
    document: Document,
    agent: AgentName,
    *,
    reuse: bool,
) -> Draft:
    parts = _base_parts(store, document) if reuse else split(document)
    saved = [store.answer(part) for _, part in parts]
    if reuse and None in saved:
        raise ConfigurationError("there is no saved answer for this document")
    if not reuse:
        if any(a is not None for a in saved):
            console.print("! This document was already processed; --reuse avoids a new model call.")
        if len(parts) > 1:
            console.print(
                f"Long class: read in {len(parts)} parts, one model call each.", markup=False
            )
        _confirm_send(state, agent, document)
    known = known_concepts(store, course)
    drafts = []
    for number, (offset, part) in enumerate(parts, 1):
        answer = saved[number - 1]
        if not reuse:
            where = (number, len(parts)) if document.is_transcript else None
            prompt = build_prompt(part, course.name, known, part=where)
            answer = _call_agent(state, agent, prompt)
            store.save_answer(part, answer)
        draft = parse_draft(answer or "")
        if len(parts) > 1:
            draft.rejected = [f"part {number}: {r}" for r in draft.rejected]
        known = [*known, *(c.name for c in draft.concepts if c.name not in known)]
        drafts.append(draft.shifted(offset))
    return merge(drafts)


def _practice(
    state: CliState,
    store: NotesStore,
    course: NoteCourse,
    document: Document,
    agent: AgentName,
    round_: int,
    *,
    reuse: bool,
) -> Draft:
    base = _base_draft(store, document)
    if base is None:
        raise ConfigurationError("build the notes of this document first, without --practice")
    answer = store.answer(document, round_) if round_ else None  # 0 is the first build
    if reuse and answer is None:
        raise ConfigurationError("there is no saved answer for this practice round")
    if not reuse:
        done = [base]
        for number in range(1, round_):
            with suppress(ConfigurationError):
                done.append(parse_draft(store.answer(document, number) or "", practice=True))
        prompt = build_practice_prompt(document, course.name, known_concepts(store, course), done)
        _confirm_send(state, agent, document)
        answer = _call_agent(state, agent, prompt)
        store.save_answer(document, answer, round_)
    draft = parse_draft(answer or "", practice=True)
    draft.timeline = base.timeline  # the source note keeps its summary by minute
    return draft


def _confirm_send(state: CliState, name: AgentName, document: Document) -> None:
    paths = state.agent_paths()
    if problem := _run(lambda: agent_problems(paths))[name.value]:
        raise ConfigurationError(f"{name.value}: {problem}")
    console.print(
        f"The text of {document.name} will be sent to the provider configured for {name.value}, "
        "using your subscription.",
        markup=False,
    )
    typer.confirm("Send it?", abort=True)


def _call_agent(state: CliState, name: AgentName, prompt: str) -> str:
    paths = state.agent_paths()
    adapter = next(a for a in adapters(paths) if a.name == name.value)
    try:
        output = _run(lambda: AgentRunner(adapter, paths).run_local(prompt))
    except HandlerFailedError as exc:
        raise ConfigurationError(str(exc)) from None
    if not output.complete:
        console.print("! The model reached its output limit: the answer is incomplete.")
    if output.usage:
        console.print(
            f"Tokens: {output.usage.input_tokens} in, {output.usage.output_tokens} out.",
            highlight=False,
        )
    return output.summary


# ---------------------------------------------------------------- ponki classes ...


def _class_tools(state: CliState) -> tuple[Rclone, ClassStore]:
    paths = state.agent_paths()
    return Rclone.for_config_dir(paths.config_dir), ClassStore(paths.data_dir)


def _fetch_class(state: CliState, number: int) -> Transcript:
    rclone, store = _class_tools(state)
    listing = store.listing()
    if not 1 <= number <= len(listing):
        raise ConfigurationError("unknown class number; see: ponki classes list")
    item = listing[number - 1]
    if (saved := store.load(item.id)) is not None:
        return saved
    console.print(f"Reading the transcript of {title_of(item.name)}…", markup=False)
    console.print("If that needs the whole video, it is deleted afterwards.", markup=False)
    return fetch(rclone, store, item)


@classes_app.command("list")
def classes_list(
    ctx: typer.Context,
    course: Annotated[
        str | None, typer.Option(help="Part of the course name, e.g. 'sistemas operativos'.")
    ] = None,
    days: Annotated[int, typer.Option(help="Only classes from the last N days.")] = 60,
) -> None:
    """Recordings shared with you on Drive, newest first. Numbers are used by fetch."""
    state = _state(ctx)
    rclone, store = _class_tools(state)
    try:
        items = rclone.shared()
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    since = datetime.now(UTC) - timedelta(days=days)
    wanted = _fold_text(course) if course else None
    found = sorted(
        (
            i
            for i in items
            if is_recording(i)
            and recorded_at(i) >= since
            and (wanted is None or wanted in _fold_text(i.name))
        ),
        key=recorded_at,
        reverse=True,
    )
    store.save_listing(found)
    table = Table(title=f"Class recordings ({len(found)})")
    for col in ("#", "Date", "Class", "Transcript"):
        table.add_column(col)
    for n, item in enumerate(found, 1):
        saved = "saved" if store.load(item.id) else ""
        table.add_row(str(n), _local(recorded_at(item)), Text(title_of(item.name)), saved)
    console.print(table)


def _fold_text(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


@classes_app.command("fetch")
def classes_fetch(
    ctx: typer.Context, number: Annotated[int, typer.Argument(help="See: ponki classes list")]
) -> None:
    """Keep one class's transcript on this PC (speakers anonymized). Nothing goes to an AI."""
    state = _state(ctx)
    try:
        transcript = _fetch_class(state, number)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    words = sum(len(c.text.split()) for c in transcript.cues)
    minutes = max(c.end for c in transcript.cues) // 60
    console.print(f"{transcript.title}: {minutes} min, {words} words.", markup=False)


@classes_app.command("watch")
def classes_watch(
    ctx: typer.Context,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the messages; send and record nothing.")
    ] = False,
) -> None:
    """Announce new class recordings on Telegram. Reads only their transcript; uses no AI."""
    state = _state(ctx)
    rclone, classes = _class_tools(state)
    if not rclone.config.exists():
        console.print("Drive is not configured on this PC; nothing to do.")
        return
    watch_store = WatchStore(state.agent_paths().data_dir)
    try:
        seen = watch_store.load()
        found = look(
            rclone.shared(),
            _snapshot(state).courses,
            seen,
            classes,
            lambda: open_drive(rclone),
            utcnow(),
        )
        pending = messages(found, auto_notes=classes.auto_notes)
        if dry_run:
            for text, _ in pending:
                console.print(text, markup=False, highlight=False)
        elif pending:
            telegram = _telegram(state)
            for text, markup in pending:
                telegram.send_now(text, html=True, reply_markup=markup)
    except PonkiError as exc:
        raise _abort(_describe(exc)) from None
    if not dry_run:
        for item in found.ready:
            classes.queue_notes(item)
        watch_store.save(seen)
    console.print(
        f"{len(found.ready)} new, {len(found.silent)} without transcript, "
        f"{len(found.failed)} unreadable."
    )


def _notices(state: CliState) -> list[Notice]:
    try:
        return active_notices(
            _academic_stores(state)[1], NoticeStore(state.agent_paths().data_dir).all()
        )
    except ConfigurationError as exc:
        err_console.print(f"! {exc}", markup=False, highlight=False)
        return []


def _saved_class(state: CliState, ref: str) -> Transcript:
    """A number from ``classes list`` or a saved transcript id such as live-20261204-0710."""
    if ref.isdigit():
        return _fetch_class(state, int(ref))
    if (saved := ClassStore(state.agent_paths().data_dir).load(ref)) is None:
        raise ConfigurationError(f"no saved class {ref!r}; see: ponki classes list")
    return saved


async def extract_notices(
    transcript: Transcript,
    course: str,
    ask: Callable[[str], Coroutine[Any, Any, AgentOutput]],
    phrases: PhraseStore,
) -> tuple[list[Notice], list[str]]:
    output = await ask(notices_prompt(transcript))
    with suppress(ConfigurationError):  # the dates are already paid for
        phrases.learn(course, parse_phrases(output.summary, transcript), class_day(transcript))
    return parse_notices(output.summary, transcript, course)


@classes_app.command("dates")
def classes_dates(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(help="Number from 'classes list' or a live-… id.")],
    course: Annotated[
        str | None, typer.Option(help="Course name for reminders (default: from the title).")
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Add them without asking.")] = False,
) -> None:
    """Find dates announced in one class (exams, tasks…) and add them to your reminders."""
    state = _state(ctx)
    paths = state.agent_paths()
    try:
        transcript = _saved_class(state, ref)
        name = course or course_of(transcript.title)
        adapter = next(a for a in adapters(paths) if a.name == _primary_agent(paths).value)
        if problem := _run(lambda: agent_problems(paths))[adapter.name]:
            raise ConfigurationError(f"{adapter.name}: {problem}")
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print(
        f"The anonymized transcript of {transcript.title} will be sent to {adapter.name}, "
        "using your subscription.",
        markup=False,
    )
    typer.confirm("Send it?", abort=True)

    async def ask(prompt: str) -> AgentOutput:
        return await AgentRunner(adapter, paths).run_local(prompt, timeout_seconds=600)

    try:
        found, dropped = _run(
            lambda: extract_notices(transcript, name, ask, PhraseStore(paths.data_dir))
        )
    except (ConfigurationError, HandlerFailedError) as exc:
        raise _abort(str(exc)) from None
    for reason in dropped:
        console.print(f"  dropped: {reason}", markup=False, highlight=False)
    if not found:
        console.print("No dates announced in this class.")
        return
    for notice in found:
        console.print(f"• {describe_notice(notice)}", markup=False, highlight=False)
        console.print(f'  min {notice.minute}: "{notice.quote}"', markup=False, highlight=False)
    if not yes:
        typer.confirm("Add them to your reminders?", abort=True)
    try:
        added = NoticeStore(paths.data_dir).add(found)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print(f"Added {len(added)}, updated {len(found) - len(added)}.")


@classes_app.command("announced")
def classes_announced(ctx: typer.Context) -> None:
    """Dates announced in class that are in your reminders."""
    state = _state(ctx)
    notices = _notices(state)
    if not notices:
        console.print("None yet. Use: ponki classes dates N")
        return
    try:
        snapshot = _academic_stores(state)[1].load()
    except ConfigurationError:
        snapshot = None
    for notice in notices:
        matched = covered_by_uedi(notice, snapshot)
        suffix = f" (ya en UEDi: {matched})" if matched else ""
        console.print(describe_notice(notice) + suffix, markup=False, highlight=False)


@classes_app.command("forget")
def classes_forget(
    ctx: typer.Context, number: Annotated[int, typer.Argument(help="See: classes announced")]
) -> None:
    """Remove a date announced in class from your reminders (a wrong or cancelled one)."""
    try:
        found = NoticeStore(_state(ctx).agent_paths().data_dir).forget(number)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    if found is None:
        raise _abort(f"no announced date #{number}")
    console.print(f"Removed: {describe_notice(found)}", markup=False, highlight=False)


@classes_app.command("token")
def classes_token(ctx: typer.Context) -> None:
    """Show the token to paste in the extension's options (made on first use)."""
    try:
        token = load_token(_state(ctx).agent_paths().config_dir, create=True)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print(token, markup=False, highlight=False)


@classes_app.command("setup")
def classes_setup(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(min=1024, max=65535)] = DEFAULT_PORT,
) -> None:
    """Install and connect the browser extension with a guided page on this PC."""
    state = _state(ctx)
    try:
        page = SetupPage(
            token=load_token(state.agent_paths().config_dir, create=True),
            receiver_port=port,
            folder=extension_folder(Path.home()),
        )
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None

    def show(url: str) -> bool:
        opened = _open_browser(url)
        console.print("Follow the steps on the page. Leave this terminal open (Ctrl-C to stop).")
        console.print("If no page opened, copy this address into Brave or Chrome:")
        console.print(url, markup=False, highlight=False, soft_wrap=True)
        return opened

    try:
        done = guide(page, show, seconds=30 * 60)
    except KeyboardInterrupt:
        done = False
    if page.paired:
        console.print("The extension is connected.")
    if not done:
        raise _abort("setup not finished; run it again when you want")
    if page.link:
        _try_meeting(state, page.link, 5, port)


@classes_app.command("live")
def classes_live(
    ctx: typer.Context,
    title: Annotated[str, typer.Option(help="Course name for the messages, e.g. 'SO2'.")],
    every: Annotated[int, typer.Option(min=3, max=60, help="Minutes between summaries.")] = 10,
    idle: Annotated[
        int, typer.Option(min=2, max=120, help="Stop after N minutes without captions.")
    ] = 15,
    port: Annotated[int, typer.Option(min=1024, max=65535)] = DEFAULT_PORT,
    no_ai: Annotated[
        bool, typer.Option("--no-ai", help="Only keyword alerts; nothing goes to a model.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the messages instead of Telegram.")
    ] = False,
) -> None:
    """Follow a Meet class through its captions: alerts and summaries on Telegram (ADR-0019).

    Needs the Ponki Meet extension (./install.sh --meet) in your browser and CC turned on in Meet.
    Stop with Ctrl+C: a final summary is sent and the anonymized transcript is kept.
    """
    _follow_class(_state(ctx), title, every, idle, port, no_ai=no_ai, dry_run=dry_run)


def _open_browser(link: str) -> bool:
    try:
        return webbrowser.open(link)
    except OSError:
        return False


@classes_app.command("calendar")
def classes_calendar(
    ctx: typer.Context,
    new: Annotated[bool, typer.Option("--set", help="Paste another secret address.")] = False,
    account: Annotated[
        int, typer.Option(min=0, max=9, help="Your Google account's number in the browser.")
    ] = 0,
    forget: Annotated[bool, typer.Option("--forget", help="Stop using the calendar.")] = False,
) -> None:
    """Take your classes from Google Calendar's secret iCal address (read-only)."""
    state = _state(ctx)
    paths = state.agent_paths()
    accesses, store = AccessStore(paths.config_dir), ScheduleStore(paths.data_dir)
    try:
        if forget:
            accesses.forget()
            schedule = store.load()
            schedule.slots = [s for s in schedule.slots if s.on is None]
            schedule.refreshed = None
            store.save(schedule)
            console.print("Calendar removed from this PC.")
            return
        access = None if new else accesses.load()
        fresh = access is None
        if access is None:
            address = typer.prompt("Secret iCal address", hide_input=True).strip()
            access = accesses.check(
                Access(url=SecretStr(address), account=str(account) if account else "")
            )
        now = utcnow()
        courses = _snapshot(state).courses
        reading = read_calendar(download_calendar(access), access, courses, now)
        if fresh:
            accesses.save(access)
        store_reading(store, reading, now)
    except PonkiError as exc:
        raise _abort(_describe(exc)) from None
    console.print(f"{len(reading.slots)} class(es) in the next days:")
    for slot in reading.slots:
        console.print(f"  {describe_slot(slot)}", markup=False, highlight=False)
    if reading.others:
        console.print("With Meet but not one of your active courses (ignored):")
        for title in sorted(reading.others):
            console.print(f"  {title}", markup=False, highlight=False)
        console.print("Your active courses in UEDi (a class needs the same name and section):")
        for name in sorted(c.name for c in courses) or ["none; run: ponki academic sync"]:
            console.print(f"  {name}", markup=False, highlight=False)


@classes_app.command("attend")
def classes_attend(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(min=1024, max=65535)] = DEFAULT_PORT,
    test: Annotated[
        str, typer.Option(help="Try it now with a Meet link of yours: no AI, no Telegram.")
    ] = "",
    minutes: Annotated[int, typer.Option(min=1, max=60, help="How long the test lasts.")] = 5,
) -> None:
    """Enter the class on your schedule now, muted, and follow it (ADR-0034). See /horario."""
    state = _state(ctx)
    if test:
        _try_meeting(state, test, minutes, port)
        return
    store = ScheduleStore(state.agent_paths().data_dir)
    try:
        if access := AccessStore(state.agent_paths().config_dir).load():
            courses = _snapshot(state).courses
            if problem := refresh_calendar(access, store, courses, utcnow()):
                _telegram(state).send_now(f"⚠️ No pude leer tu calendario de Google: {problem}")
        slot = store.load().due(utcnow())
        if slot is None:
            console.print("No class now.")
            return
        day = utcnow().astimezone(LOCAL).date()
        sender = _telegram(state).sender

        async def tell(text: str, markup: dict[str, Any] | None) -> None:
            try:
                await sender.send(text, html=True, reply_markup=markup)
            except PonkiError as exc:  # the class matters more than the notice
                err_console.print(f"! {exc}", markup=False, highlight=False)

        if _run(lambda: wait_for_start(slot, day, store, tell, utcnow)):

            async def enter(receiver: Receiver, stop: asyncio.Event) -> None:
                await supervise(slot, day, store, receiver, tell, stop, _open_browser, utcnow)

            _follow_class(state, slot.course, None, 20, port, join=slot.code, enter=enter)
        store.mark(slot.number, done=day)
    except PonkiError as exc:
        raise _abort(_describe(exc)) from None


def _try_meeting(state: CliState, link: str, minutes: int, port: int) -> None:
    found = LINK.fullmatch(link.strip())
    if found is None:
        raise _abort("that is not a Meet link, like https://meet.google.com/abc-defg-hij")
    now = datetime.now(LOCAL)
    slot = Slot(
        number=1,
        course="Prueba",
        days=[now.weekday()],
        start=now.time(),
        end=(now + timedelta(minutes=minutes) - GRACE).time(),
        code=found[1],
        account=found[2] or "",
    )
    with tempfile.TemporaryDirectory() as folder:  # your schedule is not touched
        store = ScheduleStore(Path(folder))
        store.save(Schedule(slots=[slot]))

        async def tell(text: str, _: dict[str, Any] | None) -> None:
            console.print(re.sub(r"</?[bi]>", "", text), markup=False, highlight=False)

        async def enter(receiver: Receiver, stop: asyncio.Event) -> None:
            async def report() -> None:
                last = None
                while True:
                    if receiver.presence != last:
                        last = receiver.presence
                        console.print(f"[Meet] {last or 'no answer yet'}", markup=False)
                    await asyncio.sleep(1)

            reporting = asyncio.create_task(report())
            try:
                await supervise(
                    slot, now.date(), store, receiver, tell, stop, _open_browser, utcnow
                )
            finally:
                reporting.cancel()

        _follow_class(
            state, "Prueba", None, 20, port,
            no_ai=True, dry_run=True, keep=False, join=slot.code, enter=enter,
        )  # fmt: skip


def _follow_class(
    state: CliState,
    title: str,
    every: int | None,
    idle: int,
    port: int,
    *,
    no_ai: bool = False,
    dry_run: bool = False,
    keep: bool = True,
    join: str = "",
    enter: Callable[[Receiver, asyncio.Event], Coroutine[Any, Any, None]] | None = None,
) -> None:
    """``every`` None: no periodic summaries, only the final one."""
    paths = state.agent_paths()
    try:
        token = load_token(paths.config_dir, create=True)
        sender = None if dry_run else _telegram(state).sender
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    adapter = next(a for a in adapters(paths) if a.name == _primary_agent(paths).value)

    async def ask(prompt: str) -> AgentOutput:
        if problem := (await agent_problems(paths))[adapter.name]:
            raise ConfigurationError(f"{adapter.name}: {problem}")
        return await AgentRunner(adapter, paths).run_local(prompt, timeout_seconds=300)

    as_html = sender is not None

    async def send(text: str) -> None:
        if sender is None:
            console.print(Text(text), "")
        else:
            await sender.send(text, silent=is_quiet(utcnow()), html=True)

    phrases = PhraseStore(paths.data_dir)
    try:
        learned = pattern(phrases.of(title))
    except ConfigurationError as exc:  # the common words still work
        err_console.print(f"! {exc}", markup=False, highlight=False)
        learned = None
    live = LiveClass(learned=learned)
    reporter = LiveReporter(
        live,
        title,
        send,
        None if no_ai else ask,
        every_seconds=every * 60 if every else sys.maxsize,
        html=as_html,
    )
    receiver = Receiver(live, token, port, join=join)
    started = datetime.now().astimezone()
    summary = None

    async def main() -> None:
        nonlocal summary
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        seen = [0]

        def tick() -> None:
            if receiver.received and not seen[0]:
                console.print("Captions are arriving.", markup=False)
            seen[0] = receiver.received

        def error(message: str) -> None:
            err_console.print(f"! {message}", markup=False, highlight=False)

        entering = asyncio.create_task(enter(receiver, stop)) if enter else None
        try:
            await follow(
                reporter,
                receiver,
                idle_seconds=idle * 60,
                stop=stop,
                on_tick=tick,
                on_error=error,
            )
        finally:
            if entering:
                entering.cancel()
                with suppress(asyncio.CancelledError):
                    await entering
        console.print("Class over: writing the final summary…", markup=False)
        try:
            summary = await reporter.final()
        except (PonkiError, HandlerFailedError) as exc:
            error(f"final summary failed: {exc}")
        if no_ai or not live.words:
            return
        try:
            found, _ = await extract_notices(
                live.transcript(live_id(started), title, started), title, ask, phrases
            )
            added = NoticeStore(paths.data_dir).add(found)
        except (PonkiError, HandlerFailedError) as exc:
            error(f"dates not extracted: {exc}")
            return
        if found:
            await send(format_detected_notices(found, len(added), html=as_html))

    console.print(
        f"Listening on 127.0.0.1:{port}. Turn on CC in Meet; the extension sends the captions.",
        markup=False,
    )
    if not no_ai and every:
        console.print(
            f"Every {every} min the new text (anonymized) goes to {adapter.name}, "
            "using your subscription.",
            markup=False,
        )
    console.print("Ctrl+C ends the class.", markup=False)
    _run(main)
    if not keep:
        for cue in live.transcript("test", title, started).cues:
            console.print(f"  {cue.speaker}: {cue.text}", markup=False, highlight=False)
        console.print(f"Test over: {live.words} words heard; nothing was saved.")
        return
    classes = ClassStore(paths.data_dir)
    transcript = save_live(classes, live, title, started)
    if transcript:
        if summary:
            classes.save_summary(transcript, summary)
        if not no_ai and not dry_run and live.words >= MIN_NEW_WORDS:
            classes.queue_notes(transcript)
        console.print(f"Kept {live.words} words, anonymized: {transcript.drive_id}.", markup=False)
    else:
        console.print("No captions arrived: is the extension set up and CC on?", markup=False)


# ---------------------------------------------------------------- ponki bot ...


def _bot(state: CliState) -> Bot:
    paths = state.agent_paths()
    config = load_config(paths.config_dir)
    if config is None:
        raise ConfigurationError("Telegram is not configured on this PC (see ADR-0014)")
    sessions, snapshots = _academic_stores(state)

    async def live(ids: list[int]) -> dict[int, bool | None]:
        session = sessions.load()
        async with MoodleClient(session.site, session.token, transport=state.transport) as c:
            return {i: await still_pending(c, i) for i in ids}

    sender = TelegramSender(config, transport=state.transport)
    return Bot(
        sender,
        BotStore(paths.data_dir),
        snapshots,
        menu=ChatMenu(paths),
        live=live,
        approver=_approver(state),
        inbox=ApprovalInbox(paths.data_dir),
        notices=NoticeStore(paths.data_dir).all,
        notes=_notes_store(state),
        quizzes=_quiz_telegram(state),
        autosubmit=_autosubmit_telegram(state),
        autoquiz=_autoquiz_telegram(state),
        practice=QuizPracticeTelegramController(
            QuizPracticeService(paths.data_dir, notes_store=_notes_store(state))
        ),
        dashboard=_dashboard_access(state, load_admin_token(paths.config_dir)),
    )


def _dashboard_access(state: CliState, admin: SecretStr | None) -> DashboardAccess | None:
    if admin is None:
        return None

    async def create_code() -> LoginCodeResponse:
        async with state.client(admin) as client:
            return await client.create_login_code()

    async def revoke_all() -> int:
        async with state.client(admin) as client:
            return (await client.revoke_sessions()).revoked

    return DashboardAccess(create_code, revoke_all, dashboard_url())


def _quiz_telegram(state: CliState) -> QuizTelegramController | None:
    """Enable Telegram quiz control plane when admin.token is configured on this PC."""
    paths = state.agent_paths()
    admin = load_admin_token(paths.config_dir)
    if admin is None:
        return None

    async def list_targets() -> Any:
        async with state.client(admin) as c:
            return (await c.list_quiz_targets()).items

    async def create_quiz_run(req: Any) -> Any:
        async with state.client(admin) as c:
            return await c.create_quiz_run(req)

    async def list_quiz_runs() -> Any:
        async with state.client(admin) as c:
            return (await c.list_quiz_runs()).items

    async def get_quiz_run(rid: UUID) -> Any:
        async with state.client(admin) as c:
            return await c.get_quiz_run(rid)

    async def cancel_quiz_run(rid: UUID, reason: str | None) -> Any:
        async with state.client(admin) as c:
            return await c.cancel_quiz_run(rid, reason)

    async def get_results(rid: UUID) -> Any:
        async with state.client(admin) as c:
            return await c.get_quiz_results(rid)

    async def compare(quiz_id: str | None) -> Any:
        async with state.client(admin) as c:
            return await c.compare_quizzes(quiz_id=quiz_id)

    async def sync_grades(rid: UUID) -> Any:
        async with state.client(admin) as c:
            return await c.sync_quiz_grades(rid)

    async def get_defaults() -> Any:
        async with state.client(admin) as c:
            return await c.get_quiz_defaults()

    async def update_defaults(req: Any) -> Any:
        async with state.client(admin) as c:
            return await c.update_quiz_defaults(req)

    async def resolve_url(url: str) -> Any:
        async with state.client(admin) as c:
            return await c.resolve_quiz_url(url)

    bridge = QuizApiBridge(
        list_targets=list_targets,
        create_quiz_run=create_quiz_run,
        list_quiz_runs=list_quiz_runs,
        get_quiz_run=get_quiz_run,
        cancel_quiz_run=cancel_quiz_run,
        get_results=get_results,
        compare=compare,
        sync_grades=sync_grades,
        get_defaults=get_defaults,
        update_defaults=update_defaults,
        resolve_url=resolve_url,
        poke_worker=lambda: _poke(state) if state.credential_store().exists() else None,
    )
    return QuizTelegramController(bridge, inbox=QuizNotificationInbox(paths.data_dir))


def _approver(state: CliState) -> Approver | None:
    """Only when ~/.config/ponki/admin.token exists (ADR-0016)."""
    paths = state.agent_paths()
    admin = load_admin_token(paths.config_dir)
    if admin is None:
        return None

    async def fetch(job_id: UUID) -> tuple[JobView, list[ArtifactView]]:
        return await _load_review(state, admin, job_id)

    async def decide(job_id: UUID, result_sha256: str, approve: bool) -> JobView:
        request = JobDecisionRequest(subject_sha256=result_sha256, note="Telegram")
        async with state.client(admin) as client:
            return await client.decide_job(job_id, request, approve=approve)

    async def waiting() -> list[JobView]:
        async with state.client(admin) as client:
            found = await client.list_jobs(status=JobStatus.WAITING_APPROVAL, limit=20)
        return found.items

    return Approver(fetch, decide, waiting, paths.artifacts)


@bot_app.command("configure-admin")
def bot_configure_admin(ctx: typer.Context, check: bool = typer.Option(False, "--check")) -> None:
    """Enable Telegram approvals and quiz controls, or check local setup offline."""
    directory = _state(ctx).credential_store().directory
    try:
        if load_config(directory) is None:
            raise ConfigurationError("Configura Telegram primero con ./install.sh")
        if load_admin_token(directory) is not None:
            console.print("admin.token ya configurado. Formato y permisos verificados.")
            return
        if check:
            raise ConfigurationError("Falta admin.token. Usa ./install.sh --telegram-admin")
        token = _admin_token()
        if token is None:
            raise ConfigurationError("Falta el token admin de PonkiOS")
        save_admin_token(directory, token)
    except (ConfigurationError, OSError) as exc:
        raise _abort(str(exc)) from None
    console.print("admin.token guardado para cuestionarios y aprobaciones de Telegram.")


@bot_app.command("serve")
def bot_serve(ctx: typer.Context) -> None:
    """Answer your messages until stopped. Each question uses your configured agent."""
    configure_logging("console", "INFO")
    bot = _bot(_state(ctx))
    with suppress(KeyboardInterrupt):
        _run(bot.serve)


@bot_app.command("ask")
def bot_ask(ctx: typer.Context, question: str) -> None:
    """Answer one question here, as the bot would. Uses your configured agent."""
    bot = _bot(_state(ctx))
    console.print(_run(lambda: bot.answer(question)), markup=False, highlight=False)


# ---------------------------------------------------------------- ponki dashboard ...


@dashboard_app.command("token")
def dashboard_token(ctx: typer.Context) -> None:
    """Show the private local bridge token to paste in the dashboard (made on first use)."""
    try:
        token = load_bridge_token(_state(ctx).agent_paths().config_dir, create=True)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print(token, markup=False, highlight=False)


@dashboard_app.command("open")
def dashboard_open(
    ctx: typer.Context,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Print a one-use code instead of opening it.")
    ] = False,
) -> None:
    """Open the dashboard already signed in and connected to this PC (ADR-0029)."""
    state = _state(ctx)
    config_dir = state.agent_paths().config_dir
    try:
        access = _dashboard_access(state, load_admin_token(config_dir) or _admin_token())
        if access is None:
            raise ConfigurationError("admin token required")
        created = _run(access.create_code)
        if not no_browser:
            pair = PairingStore(config_dir).create()
            if webbrowser.open(login_link(access.url, created.code, pair=pair)):
                console.print("Dashboard abierto en tu navegador.", markup=False)
                return
    except (ConfigurationError, OSError) as exc:
        raise _abort(str(exc)) from None
    console.print(
        f"Abre {access.url} y escribe {format_login_code(created.code)} "
        f"(una vez, {LOGIN_CODE_TTL_MINUTES} minutos).",
        markup=False,
        highlight=False,
    )


@dashboard_app.command("serve")
def dashboard_serve(
    ctx: typer.Context,
    port: Annotated[int, typer.Option(min=1024, max=65535)] = DEFAULT_BRIDGE_PORT,
    origin: Annotated[
        list[str] | None,
        typer.Option(
            "--origin",
            help="Allowed dashboard origin (repeatable), e.g. https://ponki-dashboard.vercel.app.",
        ),
    ] = None,
) -> None:
    """Serve local academic data read-only on 127.0.0.1 for the dashboard (ADR-0025)."""
    state = _state(ctx)
    paths = state.agent_paths()
    try:
        token = load_bridge_token(paths.config_dir, create=True)
        origins = resolve_origins(origin or ())
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None

    data = LocalAcademicData(paths.config_dir, paths.data_dir)
    server = DashboardBridgeServer(
        data=data,
        token=token,
        port=port,
        allowed_origins=origins,
        pair=PairingStore(paths.config_dir).consume,
    )

    async def main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        bound = await server.start()
        console.print(
            f"Local dashboard bridge listening on http://127.0.0.1:{bound} (read-only).",
            markup=False,
            highlight=False,
        )
        console.print(
            "Allowed origins: " + ", ".join(origins),
            markup=False,
            highlight=False,
        )
        console.print(
            "Run 'ponki dashboard open' to sign in and connect this browser.",
            markup=False,
        )
        console.print("Ctrl+C stops the bridge.", markup=False)
        try:
            await stop.wait()
        finally:
            await server.close()

    _run(main)


# ---------------------------------------------------------------- ponki doctor & backup ...


@app.command("doctor")
def doctor(
    ctx: typer.Context,
    offline: Annotated[
        bool, typer.Option("--offline", help="Skip checking the Cloud API /health endpoint.")
    ] = False,
) -> None:
    """Check local security permissions (0600), API reachability, UEDi freshness and tools."""
    state = _state(ctx)
    paths = state.agent_paths()

    async def check_api() -> bool:
        async with state.client(None) as client:
            health = await client.health()
        return health.status == "ok"

    results = _run(
        lambda: run_doctor(
            paths.config_dir,
            paths.data_dir,
            check_api=None if offline else check_api,
        )
    )
    table = Table(title="PonkiOS Doctor")
    for col in ("Check", "Status", "Detail"):
        table.add_column(col)
    styles = {"ok": "green", "warn": "yellow", "fail": "red"}
    for item in results:
        table.add_row(
            Text(item.name),
            Text(item.status.upper(), style=styles[item.status]),
            Text(item.detail),
        )
    console.print(table)
    if any(item.status == "fail" for item in results):
        raise typer.Exit(1)


@backup_app.command("create")
def backup_create(
    ctx: typer.Context,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Destination .tar.gz path (default in current dir)."),
    ] = None,
) -> None:
    """Archive ~/.local/share/ponki with a SHA-256 manifest (0600). Secrets are never included."""
    paths = _state(ctx).agent_paths()
    now = utcnow()
    dest = output or Path(f"ponki-data-{now:%Y%m%d-%H%M%S}.tar.gz")
    try:
        summary = create_backup(paths.data_dir, dest, now=now)
    except OSError as exc:
        raise _abort(f"could not create backup: {type(exc).__name__}") from None
    console.print(
        f"[green]✓[/] Backup created: {summary.archive} "
        f"({summary.file_count} files, {summary.total_bytes} bytes, mode 0600).",
        highlight=False,
    )
    console.print(
        "Encrypt it before copying off this PC (e.g. `age -p` or `gpg -c`). "
        "Secrets in ~/.config/ponki/ were intentionally excluded."
    )


@backup_app.command("verify")
def backup_verify(
    archive: Annotated[Path, typer.Argument(help="Backup .tar.gz file to verify.")],
) -> None:
    """Verify every file's path safety and SHA-256 against the embedded manifest."""
    check = verify_backup(archive)
    if not check.ok:
        for problem in check.problems:
            console.print(f"✗ {problem}", markup=False, highlight=False)
        raise _abort("backup verification failed")
    console.print(
        f"[green]✓[/] Verified {check.file_count} file(s) ({check.total_bytes} bytes, "
        f"created {check.created_at}).",
        highlight=False,
    )


@backup_app.command("restore")
def backup_restore(
    ctx: typer.Context,
    archive: Annotated[Path, typer.Argument(help="Verified backup .tar.gz file.")],
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Allow restoring into a non-empty data directory.")
    ] = False,
) -> None:
    """Verify and restore ~/.local/share/ponki from a backup. Stop PonkiOS services first."""
    paths = _state(ctx).agent_paths()
    check = verify_backup(archive)
    if not check.ok:
        for problem in check.problems:
            console.print(f"✗ {problem}", markup=False, highlight=False)
        raise _abort("backup verification failed; nothing was changed")
    console.print(
        f"Restore {check.file_count} file(s) ({check.total_bytes} bytes) into {paths.data_dir}",
        markup=False,
    )
    typer.confirm("Continue?", abort=True)
    try:
        restore_backup(archive, paths.data_dir, overwrite=overwrite)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    except OSError as exc:
        raise _abort(f"restore failed: {type(exc).__name__}") from None
    console.print("[green]✓[/] Backup restored (mode 0600).")


if __name__ == "__main__":  # pragma: no cover
    app()
