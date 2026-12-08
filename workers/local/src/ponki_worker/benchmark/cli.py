"""Typer + Rich CLI commands for ``ponki benchmark ...`` (ADR-0027)."""

import asyncio
import importlib.util
import stat
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import UUID

import httpx
import typer
from pydantic import SecretStr, ValidationError
from rich.console import Console
from rich.table import Table
from rich.text import Text

from ponki_contracts.benchmarks import (
    AIProviderName,
    BenchmarkCreateRequest,
    BenchmarkEngine,
    BenchmarkExecutionConfig,
    BenchmarkJobPayload,
    BenchmarkMode,
    BenchmarkMultimodalConfig,
    BenchmarkTargetCreateRequest,
    BenchmarkTargetStatusUpdateRequest,
    BenchmarkUserDefaults,
    BenchmarkUserDefaultsUpdateRequest,
    ContextMode,
    ManualAnswerKeyImportRequest,
    MoodleAuthMode,
    MultimodalMode,
    ResponseMode,
    TimeoutPolicy,
)
from ponki_contracts.moodle_url import MoodleUrlError, parse_moodle_quiz_url
from ponki_worker.agents import agent_problems
from ponki_worker.benchmark.exporter import (
    export_csv_bytes,
    export_excel_bytes,
    export_json_bytes,
    export_zip_bundle_bytes,
)
from ponki_worker.benchmark.runner import BenchmarkRunner
from ponki_worker.benchmark.storage import LocalBenchmarkStore
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.integrations.moodle.browser import PersistentBrowserService
from ponki_worker.integrations.moodle.connections import MoodleConnectionManager
from ponki_worker.integrations.moodle.errors import MoodleTargetError
from ponki_worker.integrations.moodle.session import (
    LocalBenchmarkDefaultsStore,
    MoodleLabTarget,
    MoodleTargetStore,
)
from ponki_worker.integrations.moodle.vision import tesseract_available
from ponki_worker.providers.base import ProviderConfigStore
from ponki_worker.settings import ADMIN_TOKEN_ENV, admin_token_from_env, parse_admin_token

console = Console()
err_console = Console(stderr=True)

benchmark_app = typer.Typer(
    help="Moodle AI Benchmark Engine (Direct, MCP, Browser + Multimodal + Deferred Grading).",
    no_args_is_help=True,
)
targets_app = typer.Typer(
    help="Manage authorized lab Moodle targets (secrets stay local 0600).",
    no_args_is_help=True,
)
defaults_app = typer.Typer(
    help="Manage per-user default benchmark settings (mode, provider, model, timeouts).",
    no_args_is_help=True,
)
benchmark_app.add_typer(targets_app, name="targets")
benchmark_app.add_typer(targets_app, name="connections")
benchmark_app.add_typer(defaults_app, name="defaults")


def _abort(message: str, code: int = 1) -> typer.Exit:
    err_console.print(f"[bold red]error:[/] {message}", markup=True, highlight=False)
    return typer.Exit(code)


def _root_state(ctx: typer.Context) -> Any:
    return ctx.find_root().obj


def _admin_token() -> SecretStr:
    token = admin_token_from_env()
    if token is None:
        raw = typer.prompt("Admin token (pka_...)", hide_input=True)
        token = parse_admin_token(raw)
    if token is None:
        raise _abort(f"admin token required: set {ADMIN_TOKEN_ENV}")
    return token


def _run_coro(coro: Any) -> Any:
    try:
        return asyncio.run(coro)
    except PonkiError as exc:
        raise _abort(str(exc)) from None


@targets_app.command("add")
def targets_add(
    ctx: typer.Context,
    slug: Annotated[str, typer.Option("--slug", help="Unique target slug, e.g. moodle-lab.")],
    label: Annotated[str, typer.Option("--label", help="Human display label.")],
    base_url: Annotated[str, typer.Option("--url", help="Authorized Moodle lab base URL.")],
    auth_mode: Annotated[
        MoodleAuthMode, typer.Option("--auth-mode")
    ] = MoodleAuthMode.PERSISTENT_SESSION,
    account_label: Annotated[
        str | None, typer.Option("--account-label", help="Account label for multi-account domains.")
    ] = None,
    is_default: Annotated[
        bool, typer.Option("--default/--no-default", help="Default account for this Moodle domain.")
    ] = False,
    username: Annotated[
        str | None, typer.Option("--username", help="Lab student username (credentials mode).")
    ] = None,
    prompt_password: Annotated[
        bool,
        typer.Option("--prompt-password", help="Prompt hidden password (stored 0600 locally)."),
    ] = False,
    prompt_token: Annotated[
        bool,
        typer.Option("--prompt-token", help="Prompt hidden Moodle Web Service token (0600 local)."),
    ] = False,
    browser_service_url: Annotated[
        str | None, typer.Option("--browser-service-url", help="Optional Camofox/HTTP browser URL.")
    ] = None,
    sync_api: Annotated[
        bool, typer.Option("--sync-api/--local-only", help="Also register metadata in PonkiOS API.")
    ] = False,
) -> None:
    """Register an authorized Moodle connection locally (mode 0600). Never prints secrets."""
    state = _root_state(ctx)
    paths = state.agent_paths()
    password_val = (
        SecretStr(typer.prompt("Moodle account password", hide_input=True))
        if prompt_password
        else None
    )
    token_val = (
        SecretStr(typer.prompt("Moodle Web Service API token", hide_input=True))
        if prompt_token
        else None
    )
    host = (urlparse(base_url).hostname or "").lower()
    worker_creds = state.credential_store().load() if state.credential_store().exists() else None
    try:
        target = MoodleLabTarget(
            slug=slug,
            label=label,
            account_label=account_label,
            is_default=is_default,
            worker_id=str(worker_creds.worker_id) if worker_creds else None,
            base_url=base_url.rstrip("/"),
            allowed_hosts=[host] if host else [],
            auth_mode=auth_mode,
            username=username,
            password=password_val,
            rest_token=token_val,
            browser_service_url=browser_service_url,
        )
    except ValidationError as exc:
        raise _abort(f"invalid target: {exc.errors()[0]['msg']}") from None

    store = MoodleTargetStore(paths.config_dir)
    if target.auth_mode is MoodleAuthMode.PERSISTENT_SESSION:
        pdir = MoodleConnectionManager(paths.config_dir).prepare_profile_dir(target)
        target = target.model_copy(update={"profile_dir": str(pdir)})
    store.save(target)
    console.print(
        f"[green]✓[/] Saved authorized connection [bold]{slug}[/] "
        f"({target.auth_mode.value}) locally (mode 0600)."
    )

    if sync_api:
        admin = _admin_token()
        req = BenchmarkTargetCreateRequest(
            slug=target.slug,
            label=target.label,
            account_label=target.account_label,
            is_default=target.is_default,
            worker_id=worker_creds.worker_id if worker_creds else None,
            base_url=target.base_url,
            allowed_hosts=list(target.effective_allowed_hosts()),
            auth_mode=target.auth_mode,
        )

        async def go() -> Any:
            async with state.client(admin) as client:
                return await client.register_benchmark_target(req)

        view = _run_coro(go())
        console.print(f"[green]✓[/] Synced connection metadata to API ({view.id}).")


@targets_app.command("list")
def targets_list(ctx: typer.Context) -> None:
    """List locally registered authorized Moodle connections (secrets redacted)."""
    paths = _root_state(ctx).agent_paths()
    store = MoodleTargetStore(paths.config_dir)
    items = store.list()
    if not items:
        console.print("[dim]No authorized Moodle connections registered yet.[/]")
        return
    table = Table(title="Authorized Moodle Connections")
    for col in ("Slug", "Account", "Default", "Auth", "Status", "URL"):
        table.add_column(col)
    for t in items:
        table.add_row(
            t.slug,
            t.account_label or t.label,
            "yes" if t.is_default else "no",
            t.auth_mode.value,
            t.connection_status.value,
            t.base_url,
        )
    console.print(table, markup=False)


@targets_app.command("set-default")
def targets_set_default(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="Connection slug to mark as default for its domain.")],
) -> None:
    """Mark one Moodle connection as the default account for its domain."""
    paths = _root_state(ctx).agent_paths()
    try:
        updated = MoodleTargetStore(paths.config_dir).set_default(slug)
    except MoodleTargetError as exc:
        raise _abort(str(exc)) from None
    console.print(f"[green]✓[/] Marked [bold]{updated.slug}[/] as default for {updated.base_url}.")


@targets_app.command("quiz-password")
def targets_quiz_password(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="Registered connection slug.")],
    quiz_id: Annotated[str, typer.Argument(help="Quiz ID requiring an additional password.")],
) -> None:
    """Store an additional quiz password locally (mode 0600; never sent to API/Telegram/AI)."""
    paths = _root_state(ctx).agent_paths()
    pwd = typer.prompt(f"Additional password for quiz {quiz_id}", hide_input=True)
    try:
        MoodleConnectionManager(paths.config_dir).set_quiz_password(slug, quiz_id, pwd)
    except MoodleTargetError as exc:
        raise _abort(str(exc)) from None
    console.print(
        f"[green]✓[/] Stored quiz password for quiz [bold]{quiz_id}[/] on [bold]{slug}[/] (0600)."
    )


@targets_app.command("verify")
def targets_verify(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="Connection slug to verify.")],
    sync_api: Annotated[bool, typer.Option("--sync-api/--local-only")] = False,
) -> None:
    """Verify session/credentials/token health and update connection status."""
    state = _root_state(ctx)
    paths = state.agent_paths()
    mgr = MoodleConnectionManager(paths.config_dir)
    res = _run_coro(mgr.probe_connection(slug))
    console.print(
        f"Connection [bold]{res.slug}[/]: [bold]{res.status.value}[/] — {res.detail or 'ok'}",
        markup=True,
        highlight=False,
    )
    if sync_api:
        admin = _admin_token()

        async def go() -> Any:
            async with state.client(admin) as client:
                return await client.update_benchmark_target_status(
                    slug,
                    BenchmarkTargetStatusUpdateRequest(
                        connection_status=res.status, status_detail=res.detail
                    ),
                )

        _run_coro(go())
        console.print("[green]✓[/] Synced connection status to API.")


@targets_app.command("login")
def targets_login(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="Connection slug to authenticate manually.")],
) -> None:
    """Guide authorized manual authentication (SSO/2FA mobile token or persistent browser)."""
    paths = _root_state(ctx).agent_paths()
    mgr = MoodleConnectionManager(paths.config_dir)
    target = mgr.store.require_authorized(slug)
    if target.auth_mode is MoodleAuthMode.API_TOKEN:
        url, passport = mgr.begin_mobile_token_auth(slug)
        console.print("Open this URL in your browser and complete SSO / 2FA login:")
        console.print(Text(url))
        link = typer.prompt("Paste the moodlemobile://token=... launch link", hide_input=True)
        mgr.complete_mobile_token_auth(slug, launch_link=link, passport=passport)
        console.print(f"[green]✓[/] Saved Moodle api_token for [bold]{slug}[/] (0600).")
        return
    pdir, login_page = _run_coro(mgr.begin_manual_browser_auth(slug))
    console.print(
        f"Persistent browser profile prepared at [bold]{pdir}[/] (mode 0700).\n"
        f"Complete SSO / 2FA login at {login_page}, then run "
        f"`ponki benchmark targets verify {slug}`."
    )


@defaults_app.command("show")
def defaults_show(
    ctx: typer.Context,
    local_only: Annotated[bool, typer.Option("--local/--api")] = True,
) -> None:
    """Show per-user default benchmark configuration."""
    state = _root_state(ctx)
    if local_only:
        d = LocalBenchmarkDefaultsStore(state.agent_paths().config_dir).load()
    else:
        admin = _admin_token()

        async def go() -> BenchmarkUserDefaults:
            async with state.client(admin) as client:
                return await client.get_benchmark_defaults()

        d = _run_coro(go())
    console.print_json(d.model_dump_json())


@defaults_app.command("set")
def defaults_set(
    ctx: typer.Context,
    default_target: Annotated[str | None, typer.Option("--target", "-t")] = None,
    mode: Annotated[BenchmarkMode | None, typer.Option("--mode")] = None,
    engine: Annotated[BenchmarkEngine | None, typer.Option("--engine")] = None,
    provider: Annotated[AIProviderName | None, typer.Option("--provider")] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    question_timeout_ms: Annotated[int | None, typer.Option("--question-timeout-ms")] = None,
    exam_timeout_ms: Annotated[int | None, typer.Option("--exam-timeout-ms")] = None,
    multimodal: Annotated[bool | None, typer.Option("--multimodal/--no-multimodal")] = None,
    sync_api: Annotated[bool, typer.Option("--sync-api/--local-only")] = False,
) -> None:
    """Save per-user default benchmark configuration locally (and optionally to the API)."""
    state = _root_state(ctx)
    store = LocalBenchmarkDefaultsStore(state.agent_paths().config_dir)
    cur = store.load()
    exec_cfg = cur.execution.model_copy(
        update={
            k: v
            for k, v in (
                ("question_timeout_ms", question_timeout_ms),
                ("exam_timeout_ms", exam_timeout_ms),
            )
            if v is not None
        }
    )
    mm_cfg = (
        cur.multimodal.model_copy(
            update={
                "enabled": multimodal,
                "mode": MultimodalMode.NATIVE if multimodal else MultimodalMode.DISABLED,
            }
        )
        if multimodal is not None
        else cur.multimodal
    )
    updated = BenchmarkUserDefaults(
        default_target=default_target if default_target is not None else cur.default_target,
        mode=mode or cur.mode,
        engine=engine or cur.engine,
        provider=provider or cur.provider,
        model=model or cur.model,
        execution=exec_cfg,
        multimodal=mm_cfg,
        metrics=cur.metrics,
    )
    store.save(updated)
    console.print("[green]✓[/] Saved local benchmark defaults.")

    if sync_api:
        admin = _admin_token()
        req = BenchmarkUserDefaultsUpdateRequest(
            default_target=updated.default_target,
            mode=updated.mode,
            engine=updated.engine,
            provider=updated.provider,
            model=updated.model,
            execution=updated.execution,
            multimodal=updated.multimodal,
            metrics=updated.metrics,
        )

        async def go() -> BenchmarkUserDefaults:
            async with state.client(admin) as client:
                return await client.update_benchmark_defaults(req)

        _run_coro(go())
        console.print("[green]✓[/] Synced benchmark defaults to PonkiOS API.")


@benchmark_app.command("resolve")
def benchmark_resolve_url(
    ctx: typer.Context,
    url: Annotated[str, typer.Argument(help="Moodle quiz URL to validate and match.")],
    local_only: Annotated[bool, typer.Option("--local/--api")] = True,
) -> None:
    """Validate a Moodle quiz URL, check SSRF rules, and match against registered targets."""
    state = _root_state(ctx)
    if local_only:
        store = MoodleTargetStore(state.agent_paths().config_dir)
        try:
            parsed, target = store.resolve_url(url)
        except (MoodleUrlError, MoodleTargetError) as exc:
            raise _abort(str(exc)) from None
        console.print(
            f"[green]✓[/] Matched target [bold]{target.slug}[/] "
            f"(page={parsed.page_kind.value}, quiz_id={parsed.quiz_id or '—'}, "
            f"attempt_id={parsed.attempt_id or '—'})"
        )
        return

    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.resolve_benchmark_url(url)

    resp = _run_coro(go())
    console.print_json(resp.model_dump_json())


@benchmark_app.command("create")
def benchmark_create(
    ctx: typer.Context,
    url: Annotated[
        str | None, typer.Option("--url", "-u", help="Direct authorized Moodle quiz URL.")
    ] = None,
    target: Annotated[
        str | None, typer.Option("--target", "-t", help="Registered target slug.")
    ] = None,
    quiz_id: Annotated[
        str | None, typer.Option("--quiz", "-q", help="Moodle lab quiz cmid/id.")
    ] = None,
    mode: Annotated[BenchmarkMode | None, typer.Option("--mode")] = None,
    engine: Annotated[BenchmarkEngine | None, typer.Option("--engine")] = None,
    provider: Annotated[AIProviderName | None, typer.Option("--provider")] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    question_timeout_ms: Annotated[int | None, typer.Option("--question-timeout-ms")] = None,
    exam_timeout_ms: Annotated[int | None, typer.Option("--exam-timeout-ms")] = None,
    response_mode: Annotated[ResponseMode | None, typer.Option("--response-mode")] = None,
    context_mode: Annotated[ContextMode | None, typer.Option("--context-mode")] = None,
    timeout_policy: Annotated[TimeoutPolicy | None, typer.Option("--timeout-policy")] = None,
    multimodal: Annotated[bool | None, typer.Option("--multimodal/--no-multimodal")] = None,
    ocr: Annotated[bool, typer.Option("--ocr/--no-ocr")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Create a benchmark run via the PonkiOS API (by --url or --target/--quiz)."""
    state = _root_state(ctx)
    if url is None and (target is None or quiz_id is None):
        raise _abort("provide either --url or both --target and --quiz")
    if url is not None:
        try:
            parse_moodle_quiz_url(url)
        except MoodleUrlError as exc:
            raise _abort(f"invalid Moodle URL: {exc}") from None

    exec_cfg: BenchmarkExecutionConfig | None = None
    if any(
        v is not None
        for v in (question_timeout_ms, exam_timeout_ms, response_mode, context_mode, timeout_policy)
    ):
        exec_cfg = BenchmarkExecutionConfig(
            question_timeout_ms=question_timeout_ms or 15_000,
            exam_timeout_ms=exam_timeout_ms or 600_000,
            response_mode=response_mode or ResponseMode.IMMEDIATE,
            context_mode=context_mode or ContextMode.INDEPENDENT,
            timeout_policy=timeout_policy or TimeoutPolicy.SKIP,
        )
    mm_cfg: BenchmarkMultimodalConfig | None = None
    if multimodal is not None or ocr:
        eff_mm = True if multimodal is None else multimodal
        mm_cfg = BenchmarkMultimodalConfig(
            enabled=eff_mm,
            mode=MultimodalMode.OCR
            if ocr
            else (MultimodalMode.NATIVE if eff_mm else MultimodalMode.DISABLED),
            ocr_enabled=ocr,
        )

    admin = _admin_token()
    try:
        req = BenchmarkCreateRequest(
            moodle_url=url,
            target=target,
            quiz_id=quiz_id,
            mode=mode,
            engine=engine,
            provider=provider,
            model=model,
            execution=exec_cfg,
            multimodal=mm_cfg,
        )
    except ValidationError as exc:
        raise _abort(f"invalid benchmark request: {exc.errors()[0]['msg']}") from None

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.create_benchmark(req)

    run = _run_coro(go())
    if as_json:
        console.print_json(run.model_dump_json())
        return
    console.print(
        f"[green]✓[/] Queued benchmark [bold]{run.id}[/] (job={run.job_id}, "
        f"exec={run.execution_status.value}, eval={run.evaluation_status.value})."
    )


@benchmark_app.command("run")
def benchmark_run_local(
    ctx: typer.Context,
    url: Annotated[
        str | None, typer.Option("--url", "-u", help="Direct authorized Moodle quiz URL.")
    ] = None,
    target: Annotated[str | None, typer.Option("--target", "-t")] = None,
    quiz_id: Annotated[str | None, typer.Option("--quiz", "-q")] = None,
    mode: Annotated[BenchmarkMode | None, typer.Option("--mode")] = None,
    engine: Annotated[BenchmarkEngine | None, typer.Option("--engine")] = None,
    provider: Annotated[AIProviderName | None, typer.Option("--provider")] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    question_timeout_ms: Annotated[int | None, typer.Option("--question-timeout-ms")] = None,
    exam_timeout_ms: Annotated[int | None, typer.Option("--exam-timeout-ms")] = None,
    multimodal: Annotated[bool | None, typer.Option("--multimodal/--no-multimodal")] = None,
) -> None:
    """Execute a benchmark directly on this local PC (by --url or --target/--quiz)."""
    paths = _root_state(ctx).agent_paths()
    defaults = LocalBenchmarkDefaultsStore(paths.config_dir).load()

    source_url: str | None = None
    attempt_id: str | None = None
    start_page: int | None = None

    if url is not None:
        tstore = MoodleTargetStore(paths.config_dir)
        try:
            parsed, matched = tstore.resolve_url(url)
        except (MoodleUrlError, MoodleTargetError) as exc:
            raise _abort(str(exc)) from None
        target = matched.slug
        quiz_id = (
            quiz_id
            or parsed.quiz_id
            or (f"attempt-{parsed.attempt_id}" if parsed.attempt_id else None)
        )
        source_url = parsed.normalized_url
        attempt_id = parsed.attempt_id
        start_page = parsed.page

    if not target or not quiz_id:
        raise _abort("provide either --url or both --target and --quiz")

    exec_cfg = defaults.execution.model_copy(
        update={
            k: v
            for k, v in (
                ("question_timeout_ms", question_timeout_ms),
                ("exam_timeout_ms", exam_timeout_ms),
            )
            if v is not None
        }
    )
    mm_cfg = (
        defaults.multimodal.model_copy(
            update={
                "enabled": multimodal,
                "mode": MultimodalMode.NATIVE if multimodal else MultimodalMode.DISABLED,
            }
        )
        if multimodal is not None
        else defaults.multimodal
    )
    payload = BenchmarkJobPayload(
        target=target,
        quiz_id=quiz_id,
        source_url=source_url,
        moodle_attempt_id=attempt_id,
        start_page=start_page,
        mode=mode or defaults.mode,
        engine=engine or BenchmarkEngine.REST,
        provider=provider or defaults.provider,
        model=model or defaults.model,
        execution=exec_cfg,
        multimodal=mm_cfg,
    )
    runner = BenchmarkRunner(config_dir=paths.config_dir, data_dir=paths.data_dir)
    result = _run_coro(runner.execute(payload))
    console.print_json(result.model_dump_json())


@benchmark_app.command("status")
def benchmark_status(
    ctx: typer.Context,
    benchmark_id: Annotated[
        UUID | None, typer.Argument(help="Optional benchmark run UUID.")
    ] = None,
    local_only: Annotated[
        bool, typer.Option("--local", help="Read local SQLite runs only.")
    ] = False,
) -> None:
    """Show benchmark execution and evaluation status."""
    state = _root_state(ctx)
    if local_only:
        store = LocalBenchmarkStore(state.agent_paths().data_dir)
        runs = [store.load_run(str(benchmark_id))] if benchmark_id else store.list_runs()
        runs = [r for r in runs if r is not None]
        table = Table(title="Local Benchmark Runs")
        for col in ("Run ID", "Target", "Quiz", "Mode", "Model", "Exec", "Eval"):
            table.add_column(col)
        for r in runs:
            table.add_row(
                r["run_id"],
                r["target_slug"],
                r["quiz_id"],
                r["mode"],
                r["model"],
                r["execution_status"],
                r["evaluation_status"],
            )
        console.print(table, markup=False)
        return

    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            if benchmark_id is not None:
                return [await client.get_benchmark(benchmark_id)]
            return (await client.list_benchmarks()).items

    items = _run_coro(go())
    table = Table(title="Benchmarks")
    for col in ("ID", "Target", "Quiz", "Mode", "Model", "Execution", "Evaluation", "Accuracy"):
        table.add_column(col)
    for r in items:
        acc = f"{r.metrics.accuracy * 100:.1f}%" if r.metrics.accuracy is not None else "pending"
        table.add_row(
            str(r.id),
            r.target_slug,
            r.quiz_id,
            r.mode.value,
            f"{r.provider}/{r.model}",
            r.execution_status.value,
            r.evaluation_status.value,
            acc,
        )
    console.print(table, markup=False)


@benchmark_app.command("cancel")
def benchmark_cancel(
    ctx: typer.Context,
    benchmark_id: Annotated[UUID, typer.Argument(help="Benchmark run UUID.")],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
) -> None:
    """Cancel a queued or running benchmark."""
    state = _root_state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.cancel_benchmark(benchmark_id, reason)

    run = _run_coro(go())
    console.print(f"Benchmark {run.id}: {run.execution_status.value}")


@benchmark_app.command("results")
def benchmark_results(
    ctx: typer.Context,
    benchmark_id: Annotated[UUID, typer.Argument(help="Benchmark run UUID.")],
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect persisted questions, AI answers, timings, and evaluation metrics."""
    state = _root_state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.get_benchmark_results(benchmark_id)

    data = _run_coro(go())
    if as_json:
        console.print_json(data.model_dump_json())
        return
    table = Table(
        title=(
            f"Benchmark {data.run.id} "
            f"({data.run.execution_status.value} / {data.run.evaluation_status.value})"
        )
    )
    for col in ("#", "QID", "Type", "Status", "Correct", "Score", "Total ms"):
        table.add_column(col)
    for res in data.results:
        corr = "pending" if res.correct is None else ("yes" if res.correct else "no")
        score = "—" if res.score is None else f"{res.score:g}/{res.max_score or 1:g}"
        table.add_row(
            str(res.question_index + 1),
            res.question_id,
            res.question_type.value,
            res.status.value,
            corr,
            score,
            f"{res.total_ms:.1f}",
        )
    console.print(table, markup=False)


@benchmark_app.command("sync-grades")
def benchmark_sync_grades(
    ctx: typer.Context,
    benchmark_id: Annotated[UUID, typer.Argument(help="Benchmark run UUID.")],
) -> None:
    """Queue deferred Moodle grade sync without re-running the exam or spending AI tokens."""
    state = _root_state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.sync_benchmark_grades(benchmark_id)

    resp = _run_coro(go())
    console.print(
        f"[green]✓[/] Queued deferred grade sync job {resp.job_id} for run {resp.run_id}."
    )


@benchmark_app.command("import-keys")
def benchmark_import_keys(
    ctx: typer.Context,
    benchmark_id: Annotated[UUID, typer.Argument(help="Benchmark run UUID.")],
    keys_file: Annotated[Path, typer.Argument(help="Path to JSON answer keys file.")],
) -> None:
    """Import official/manual answer keys and recalculate metrics."""
    state = _root_state(ctx)
    try:
        req = ManualAnswerKeyImportRequest.model_validate_json(
            keys_file.read_text(encoding="utf-8")
        )
    except (OSError, ValidationError) as exc:
        raise _abort(f"invalid answer keys file: {exc}") from None
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.import_benchmark_answer_keys(benchmark_id, req)

    res = _run_coro(go())
    console.print(
        f"[green]✓[/] Imported keys: evaluation={res.run.evaluation_status.value}, "
        f"accuracy={res.run.metrics.accuracy}"
    )


@benchmark_app.command("export")
def benchmark_export(
    ctx: typer.Context,
    benchmark_id: Annotated[str, typer.Argument(help="Benchmark run UUID.")],
    fmt: Annotated[str, typer.Option("--format", "-f", help="json | csv | xlsx | zip")] = "json",
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    local_only: Annotated[bool, typer.Option("--local")] = False,
) -> None:
    """Export benchmark results and evidence as JSON, CSV, Excel (.xlsx), or ZIP."""
    state = _root_state(ctx)
    paths = state.agent_paths()
    fmt = fmt.lower()
    if fmt not in ("json", "csv", "xlsx", "zip"):
        raise _abort("--format must be json, csv, xlsx, or zip")

    evidence_dir: Path | None = None
    if local_only:
        store = LocalBenchmarkStore(paths.data_dir)
        run_meta = store.load_run(benchmark_id)
        if run_meta is None:
            raise _abort(f"local run {benchmark_id} not found")
        questions = store.load_questions(benchmark_id)
        results: list[Any] = store.load_results(benchmark_id)
        evidence_dir = Path(run_meta["evidence_dir"])
    else:
        admin = _admin_token()

        async def go() -> Any:
            async with state.client(admin) as client:
                return await client.get_benchmark_results(UUID(benchmark_id))

        data = _run_coro(go())
        run_meta = data.run.model_dump(mode="json")
        questions = data.questions
        results = list(data.results)
        local_ev = LocalBenchmarkStore(paths.data_dir).evidence_dir(benchmark_id)
        if local_ev.is_dir():
            evidence_dir = local_ev

    if fmt == "json":
        raw = export_json_bytes(run_meta, questions, results)
    elif fmt == "csv":
        raw = export_csv_bytes(results)
    elif fmt == "xlsx":
        raw = export_excel_bytes(run_meta, questions, results)
    else:
        raw = export_zip_bundle_bytes(run_meta, questions, results, evidence_dir=evidence_dir)

    dest = output or Path(f"benchmark_{benchmark_id[:8]}.{fmt}")
    dest.write_bytes(raw)
    console.print(f"[green]✓[/] Exported {len(raw)} bytes to {dest}", markup=False)


@benchmark_app.command("doctor")
def benchmark_doctor(
    ctx: typer.Context,
    check_connectivity: Annotated[
        bool, typer.Option("--check-connectivity/--no-check-connectivity")
    ] = False,
) -> None:
    """Diagnose Worker, Moodle targets, browser, agents, MCP, multimodal, providers & perms."""
    state = _root_state(ctx)
    paths = state.agent_paths()
    checks: list[tuple[str, str, str]] = []

    # 1. Worker registration
    try:
        creds = state.credential_store().load()
        checks.append(
            (
                "Worker credentials",
                "OK" if creds else "WARN",
                f"registered={creds.name}" if creds else "not registered",
            )
        )
    except ConfigurationError as exc:
        checks.append(("Worker credentials", "FAIL", str(exc)))

    # 2. Authorized Moodle targets & permissions (never print secrets)
    target_store = MoodleTargetStore(paths.config_dir)
    targets: list[MoodleLabTarget] = []
    if target_store.path.exists():
        mode = stat.S_IMODE(target_store.path.stat().st_mode)
        if mode & 0o077:
            checks.append(("Targets permissions", "FAIL", f"{target_store.path} is not 0600"))
        else:
            checks.append(("Targets permissions", "OK", "0600 private"))
            try:
                targets = target_store.list()
                checks.append(
                    ("Moodle targets", "OK" if targets else "WARN", f"{len(targets)} target(s)")
                )
            except ConfigurationError as exc:
                checks.append(("Moodle targets", "FAIL", str(exc)))
    else:
        checks.append(
            ("Moodle targets", "WARN", "none registered yet (ponki benchmark targets add)")
        )

    # 3. Optional Moodle connectivity check
    if check_connectivity and targets:

        async def _ping_targets() -> list[tuple[str, str, str]]:
            out: list[tuple[str, str, str]] = []
            async with httpx.AsyncClient(
                timeout=8.0, verify=True, follow_redirects=False
            ) as client:
                for t in targets:
                    try:
                        r = await client.get(t.base_url)
                        out.append(
                            (
                                f"Moodle {t.slug}",
                                "OK" if r.status_code < 500 else "WARN",
                                f"HTTP {r.status_code}",
                            )
                        )
                    except httpx.HTTPError as exc:
                        out.append((f"Moodle {t.slug}", "FAIL", type(exc).__name__))
            return out

        checks.extend(asyncio.run(_ping_targets()))

    # 4. Browser availability
    binfo = PersistentBrowserService.probe()
    checks.append(
        (
            "Browser runtime",
            "OK" if (binfo.playwright_available or binfo.system_browser) else "WARN",
            f"playwright={binfo.playwright_available}, system={binfo.system_browser or 'none'}",
        )
    )

    # 5. Agents (OpenCode & Codex)
    problems = asyncio.run(agent_problems(paths))
    for name, prob in problems.items():
        checks.append((f"Agent {name}", "OK" if prob is None else "WARN", prob or "ready"))

    # 6. MCP SDK & multimodal libs
    has_mcp = importlib.util.find_spec("mcp") is not None
    has_pil = importlib.util.find_spec("PIL") is not None
    has_openpyxl = importlib.util.find_spec("openpyxl") is not None
    has_bs4 = importlib.util.find_spec("bs4") is not None
    checks.append(("MCP SDK", "OK" if has_mcp else "FAIL", "installed" if has_mcp else "missing"))
    checks.append(
        (
            "Multimodal & Export",
            "OK" if (has_pil and has_bs4 and has_openpyxl) else "FAIL",
            (
                f"pillow={has_pil}, bs4={has_bs4}, openpyxl={has_openpyxl}, "
                f"tesseract={tesseract_available()}"
            ),
        )
    )

    # 7. Providers config (never print secrets!)
    try:
        pcfg = ProviderConfigStore(paths.config_dir).load()
        checks.append(
            (
                "AI Providers",
                "OK",
                (
                    f"openai_key={'configured' if pcfg.openai_api_key else 'not set'}, "
                    f"ollama={pcfg.ollama_base_url}"
                ),
            )
        )
    except ConfigurationError as exc:
        checks.append(("AI Providers", "FAIL", str(exc)))

    table = Table(title="PonkiOS Benchmark Doctor")
    for col in ("Component", "Status", "Detail"):
        table.add_column(col)
    styles = {"OK": "green", "WARN": "yellow", "FAIL": "red"}
    for name, status, detail in checks:
        table.add_row(Text(name), Text(status, style=styles[status]), Text(detail))
    console.print(table)
    if any(s == "FAIL" for _, s, _ in checks):
        raise typer.Exit(1)
