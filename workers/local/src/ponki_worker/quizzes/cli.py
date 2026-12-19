"""Typer + Rich CLI commands for ``ponki quiz ...`` (ADR-0027)."""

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

from ponki_contracts.moodle_url import MoodleUrlError, parse_moodle_quiz_url
from ponki_contracts.quizzes import (
    AIProviderName,
    ContextMode,
    ManualAnswerKeyImportRequest,
    MoodleAuthMode,
    MultimodalMode,
    QuizCreateRequest,
    QuizEngine,
    QuizExecutionConfig,
    QuizMode,
    QuizMultimodalConfig,
    QuizTargetCreateRequest,
    QuizTargetStatusUpdateRequest,
    QuizTargetView,
    QuizUserDefaults,
    QuizUserDefaultsUpdateRequest,
    ResponseMode,
    TimeoutPolicy,
)
from ponki_worker.agents import agent_problems
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.integrations.moodle.browser import (
    PersistentBrowserService,
    open_manual_login_browser,
)
from ponki_worker.integrations.moodle.connections import MoodleConnectionManager
from ponki_worker.integrations.moodle.errors import MoodleTargetError
from ponki_worker.integrations.moodle.session import (
    LocalQuizDefaults,
    LocalQuizDefaultsStore,
    MoodleLabTarget,
    MoodleTargetStore,
)
from ponki_worker.integrations.moodle.vision import tesseract_available
from ponki_worker.notes import NotesStore
from ponki_worker.providers.base import ProviderConfigStore
from ponki_worker.quizzes.exporter import (
    export_csv_bytes,
    export_excel_bytes,
    export_json_bytes,
    export_zip_bundle_bytes,
)
from ponki_worker.quizzes.local_ai import LocalExamPayload, resolve_exam_ai
from ponki_worker.quizzes.practice import QuizPracticeService
from ponki_worker.quizzes.runner import QuizRunner
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.settings import ADMIN_TOKEN_ENV, admin_token_from_env, parse_admin_token

console = Console()
err_console = Console(stderr=True)

quiz_app = typer.Typer(
    help="Moodle AI Quiz Engine (Direct, MCP, Browser + Multimodal + Deferred Grading).",
    no_args_is_help=True,
)
targets_app = typer.Typer(
    help="Manage authorized lab Moodle targets (secrets stay local 0600).",
    no_args_is_help=True,
)
defaults_app = typer.Typer(
    help="Manage per-user default quiz settings (mode, provider, model, timeouts).",
    no_args_is_help=True,
)
practice_app = typer.Typer(
    help="Nightly answer-hidden self-assessment worksheets from saved local quizzes.",
    no_args_is_help=True,
)
quiz_app.add_typer(targets_app, name="targets")
quiz_app.add_typer(targets_app, name="connections")
quiz_app.add_typer(defaults_app, name="defaults")
quiz_app.add_typer(practice_app, name="practice")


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
        _sync_target(state, target)


@targets_app.command("link-academic")
def link_academic(
    ctx: typer.Context,
    slug: Annotated[str, typer.Option("--slug")] = "academic",
    sync_api: Annotated[bool, typer.Option("--sync-api/--local-only")] = False,
) -> None:
    """Authorize reuse of the current academic session for a Moodle lab account."""
    state = _root_state(ctx)
    store = MoodleTargetStore(state.agent_paths().config_dir)
    try:
        worker = state.credential_store().load()
        if sync_api and worker is None:
            raise ConfigurationError("Registra este worker antes de sincronizar con la API.")
        target = store.academic_target(slug, worker_id=str(worker.worker_id) if worker else None)
        if sync_api:
            _sync_target(state, target)
        store.save(target)
    except ValidationError:
        raise _abort("Revisa el identificador de conexión y la sesión académica.") from None
    except (PonkiError, OSError) as exc:
        raise _abort(str(exc)) from None
    console.print(
        f"Cuenta académica vinculada a {target.slug} para la API de Moodle. "
        "El navegador puede requerir acceso adicional."
    )


async def _existing_link(client: Any, target: MoodleLabTarget) -> QuizTargetView | None:
    for remote in (await client.list_quiz_targets()).items:
        if remote.slug != target.slug:
            continue
        if (
            not remote.enabled
            or remote.base_url.rstrip("/") != target.base_url
            or remote.auth_mode != target.auth_mode
            or not target.worker_id
            or str(remote.worker_id) != target.worker_id
            or remote.label != target.label
        ):
            raise ConfigurationError("El nombre está ocupado en la API. Elige otro --slug.")
        return remote
    return None


def _sync_target(state: Any, target: MoodleLabTarget) -> None:
    admin = _admin_token()
    req = QuizTargetCreateRequest(
        slug=target.slug,
        label=target.label,
        account_label=target.account_label,
        is_default=target.is_default,
        worker_id=UUID(target.worker_id) if target.worker_id else None,
        base_url=target.base_url,
        allowed_hosts=list(target.effective_allowed_hosts()),
        auth_mode=target.auth_mode,
    )

    async def go() -> Any:
        async with state.client(admin) as client:
            if target.academic_user_id is not None:
                existing = await _existing_link(client, target)
                if existing is not None:
                    return existing
            return await client.register_quiz_target(req)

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
            "academic" if t.academic_user_id is not None else t.auth_mode.value,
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
                local = mgr.store.require_authorized(slug)
                if local.academic_user_id is not None and not await _existing_link(client, local):
                    raise ConfigurationError("Vincula la conexión con link-academic --sync-api.")
                return await client.update_quiz_target_status(
                    slug,
                    QuizTargetStatusUpdateRequest(
                        connection_status=res.status, status_detail=res.detail
                    ),
                )

        _run_coro(go())
        console.print("[green]✓[/] Synced connection status to API.")


@targets_app.command("login")
def targets_login(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="Connection slug to authenticate manually.")],
    open_browser: Annotated[
        bool,
        typer.Option(
            "--open-browser/--no-browser",
            help="Open a visible Chromium window with the persistent profile.",
        ),
    ] = True,
    sync_api: Annotated[
        bool,
        typer.Option(
            "--sync-api/--local-only",
            help="Sync connected status to PonkiOS API after browser login.",
        ),
    ] = False,
) -> None:
    """Guide authorized manual authentication (SSO/2FA mobile token or persistent browser)."""
    state = _root_state(ctx)
    paths = state.agent_paths()
    mgr = MoodleConnectionManager(paths.config_dir)
    target = mgr.store.get(slug)
    if target is not None and target.academic_user_id is not None:
        raise _abort("Renueva la sesión vinculada con ponki academic login.")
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
    if not open_browser:
        console.print(
            f"Persistent browser profile prepared at [bold]{pdir}[/] (mode 0700).\n"
            f"Complete SSO / 2FA login at {login_page}, then run "
            f"`ponki quiz targets verify {slug}`."
        )
        return

    console.print(
        f"Opening persistent browser for [bold]{slug}[/] (profile: {pdir})...\n"
        f"Complete SSO / 2FA login at {login_page}."
    )

    async def _wait_for_enter() -> None:
        await asyncio.to_thread(
            typer.prompt,
            "Pulsa Enter aquí cuando hayas iniciado sesión en el campus",
            default="",
            show_default=False,
        )

    cookies = _run_coro(
        open_manual_login_browser(
            target,
            login_url=login_page,
            wait_for_user=_wait_for_enter,
            config_dir=paths.config_dir,
        )
    )
    updated = _run_coro(mgr.complete_manual_browser_auth(slug, cookies=cookies))
    if cookies:
        console.print(
            f"[green]✓[/] Saved persistent browser session for [bold]{slug}[/] "
            f"({len(cookies)} cookies, mode 0600)."
        )
    else:
        console.print(
            f"[green]✓[/] Saved persistent browser profile for [bold]{slug}[/] (mode 0700)."
        )
    if sync_api:
        admin = _admin_token()

        async def go() -> Any:
            async with state.client(admin) as client:
                return await client.update_quiz_target_status(
                    slug,
                    QuizTargetStatusUpdateRequest(
                        connection_status=updated.connection_status,
                        status_detail=updated.status_detail,
                    ),
                )

        _run_coro(go())
        console.print("[green]✓[/] Synced connection status to API.")


@defaults_app.command("show")
def defaults_show(
    ctx: typer.Context,
    local_only: Annotated[bool, typer.Option("--local/--api")] = True,
) -> None:
    """Show per-user default quiz configuration."""
    state = _root_state(ctx)
    if local_only:
        d = LocalQuizDefaultsStore(state.agent_paths().config_dir).load()
    else:
        admin = _admin_token()

        async def go() -> QuizUserDefaults:
            async with state.client(admin) as client:
                return await client.get_quiz_defaults()

        d = _run_coro(go())
    console.print_json(d.model_dump_json())


@defaults_app.command("set")
def defaults_set(
    ctx: typer.Context,
    default_target: Annotated[str | None, typer.Option("--target", "-t")] = None,
    mode: Annotated[QuizMode | None, typer.Option("--mode")] = None,
    engine: Annotated[QuizEngine | None, typer.Option("--engine")] = None,
    provider: Annotated[AIProviderName | None, typer.Option("--provider")] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    question_timeout_ms: Annotated[int | None, typer.Option("--question-timeout-ms")] = None,
    exam_timeout_ms: Annotated[int | None, typer.Option("--exam-timeout-ms")] = None,
    multimodal: Annotated[bool | None, typer.Option("--multimodal/--no-multimodal")] = None,
    sync_api: Annotated[bool, typer.Option("--sync-api/--local-only")] = False,
    follow_chat: Annotated[
        bool | None,
        typer.Option(
            "--follow-chat/--independent",
            help="Use the Telegram agent or independent settings for local exams.",
        ),
    ] = None,
) -> None:
    """Save per-user default quiz configuration locally (and optionally to the API)."""
    state = _root_state(ctx)
    store = LocalQuizDefaultsStore(state.agent_paths().config_dir)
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
    updated = LocalQuizDefaults(
        follow_chat=follow_chat
        if follow_chat is not None
        else (cur.follow_chat and provider is None and model is None),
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
    console.print("[green]✓[/] Saved local quiz defaults.")

    if sync_api:
        admin = _admin_token()
        req = QuizUserDefaultsUpdateRequest(
            default_target=updated.default_target,
            mode=updated.mode,
            engine=updated.engine,
            provider=updated.provider,
            model=updated.model,
            execution=updated.execution,
            multimodal=updated.multimodal,
            metrics=updated.metrics,
        )

        async def go() -> QuizUserDefaults:
            async with state.client(admin) as client:
                return await client.update_quiz_defaults(req)

        _run_coro(go())
        console.print("[green]✓[/] Synced quiz defaults to PonkiOS API.")


@quiz_app.command("resolve")
def quiz_resolve_url(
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
            return await client.resolve_quiz_url(url)

    resp = _run_coro(go())
    console.print_json(resp.model_dump_json())


@quiz_app.command("create")
def quiz_create(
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
    mode: Annotated[QuizMode | None, typer.Option("--mode")] = None,
    engine: Annotated[QuizEngine | None, typer.Option("--engine")] = None,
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
    """Create a quiz run via the PonkiOS API (by --url or --target/--quiz)."""
    state = _root_state(ctx)
    if url is None and (target is None or quiz_id is None):
        raise _abort("provide either --url or both --target and --quiz")
    if url is not None:
        try:
            parse_moodle_quiz_url(url)
        except MoodleUrlError as exc:
            raise _abort(f"invalid Moodle URL: {exc}") from None

    exec_cfg: QuizExecutionConfig | None = None
    if any(
        v is not None
        for v in (question_timeout_ms, exam_timeout_ms, response_mode, context_mode, timeout_policy)
    ):
        exec_cfg = QuizExecutionConfig(
            question_timeout_ms=question_timeout_ms or 15_000,
            exam_timeout_ms=exam_timeout_ms or 600_000,
            response_mode=response_mode or ResponseMode.IMMEDIATE,
            context_mode=context_mode or ContextMode.INDEPENDENT,
            timeout_policy=timeout_policy or TimeoutPolicy.SKIP,
        )
    mm_cfg: QuizMultimodalConfig | None = None
    if multimodal is not None or ocr:
        eff_mm = True if multimodal is None else multimodal
        mm_cfg = QuizMultimodalConfig(
            enabled=eff_mm,
            mode=MultimodalMode.OCR
            if ocr
            else (MultimodalMode.NATIVE if eff_mm else MultimodalMode.DISABLED),
            ocr_enabled=ocr,
        )

    admin = _admin_token()
    try:
        req = QuizCreateRequest(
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
        raise _abort(f"invalid quiz request: {exc.errors()[0]['msg']}") from None

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.create_quiz_run(req)

    run = _run_coro(go())
    if as_json:
        console.print_json(run.model_dump_json())
        return
    console.print(
        f"[green]✓[/] Queued quiz [bold]{run.id}[/] (job={run.job_id}, "
        f"exec={run.execution_status.value}, eval={run.evaluation_status.value})."
    )


@quiz_app.command("run")
def quiz_run_local(
    ctx: typer.Context,
    url: Annotated[
        str | None, typer.Option("--url", "-u", help="Direct authorized Moodle quiz URL.")
    ] = None,
    target: Annotated[str | None, typer.Option("--target", "-t")] = None,
    quiz_id: Annotated[str | None, typer.Option("--quiz", "-q")] = None,
    mode: Annotated[QuizMode | None, typer.Option("--mode")] = None,
    engine: Annotated[QuizEngine | None, typer.Option("--engine")] = None,
    provider: Annotated[AIProviderName | None, typer.Option("--provider")] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    question_timeout_ms: Annotated[int | None, typer.Option("--question-timeout-ms")] = None,
    exam_timeout_ms: Annotated[int | None, typer.Option("--exam-timeout-ms")] = None,
    multimodal: Annotated[bool | None, typer.Option("--multimodal/--no-multimodal")] = None,
) -> None:
    """Execute a quiz directly on this local PC (by --url or --target/--quiz)."""
    paths = _root_state(ctx).agent_paths()
    defaults = LocalQuizDefaultsStore(paths.config_dir).load()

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
    if provider or model:
        defaults = defaults.model_copy(
            update={
                "follow_chat": False,
                "provider": provider or defaults.provider,
                "model": model or defaults.model,
            }
        )
    ai = resolve_exam_ai(paths, defaults)
    if ai.override and ai.override.adapter.problem():
        raise _abort("Check ponki agent status before starting.")
    payload = LocalExamPayload(
        target=target,
        quiz_id=quiz_id,
        source_url=source_url,
        moodle_attempt_id=attempt_id,
        start_page=start_page,
        mode=mode or defaults.mode,
        engine=engine or QuizEngine.REST,
        provider=ai.provider,
        model=ai.model,
        execution=exec_cfg,
        multimodal=mm_cfg,
    )
    runner = QuizRunner(config_dir=paths.config_dir, data_dir=paths.data_dir)
    result = _run_coro(runner.execute(payload, provider_override=ai.override))
    console.print_json(result.model_dump_json())


@quiz_app.command("status")
def quiz_status(
    ctx: typer.Context,
    run_id: Annotated[UUID | None, typer.Argument(help="Optional quiz run UUID.")] = None,
    local_only: Annotated[
        bool, typer.Option("--local", help="Read local SQLite runs only.")
    ] = False,
) -> None:
    """Show quiz execution and evaluation status."""
    state = _root_state(ctx)
    if local_only:
        store = LocalQuizStore(state.agent_paths().data_dir)
        runs = [store.load_run(str(run_id))] if run_id else store.list_runs()
        runs = [r for r in runs if r is not None]
        table = Table(title="Local Quiz Runs")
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
            if run_id is not None:
                return [await client.get_quiz_run(run_id)]
            return (await client.list_quiz_runs()).items

    items = _run_coro(go())
    table = Table(title="Quizzes")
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


@quiz_app.command("cancel")
def quiz_cancel(
    ctx: typer.Context,
    run_id: Annotated[UUID, typer.Argument(help="Quiz run UUID.")],
    reason: Annotated[str | None, typer.Option("--reason")] = None,
) -> None:
    """Cancel a queued or running quiz run."""
    state = _root_state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.cancel_quiz_run(run_id, reason)

    run = _run_coro(go())
    console.print(f"Quiz {run.id}: {run.execution_status.value}")


@quiz_app.command("results")
def quiz_results(
    ctx: typer.Context,
    run_id: Annotated[UUID, typer.Argument(help="Quiz run UUID.")],
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect persisted questions, AI answers, timings, and evaluation metrics."""
    state = _root_state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.get_quiz_results(run_id)

    data = _run_coro(go())
    if as_json:
        console.print_json(data.model_dump_json())
        return
    table = Table(
        title=(
            f"Quiz {data.run.id} "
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


@quiz_app.command("sync-grades")
def quiz_sync_grades(
    ctx: typer.Context,
    run_id: Annotated[UUID, typer.Argument(help="Quiz run UUID.")],
) -> None:
    """Queue deferred Moodle grade sync without re-running the exam or spending AI tokens."""
    state = _root_state(ctx)
    admin = _admin_token()

    async def go() -> Any:
        async with state.client(admin) as client:
            return await client.sync_quiz_grades(run_id)

    resp = _run_coro(go())
    console.print(
        f"[green]✓[/] Queued deferred grade sync job {resp.job_id} for run {resp.run_id}."
    )


@quiz_app.command("import-keys")
def quiz_import_keys(
    ctx: typer.Context,
    run_id: Annotated[UUID, typer.Argument(help="Quiz run UUID.")],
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
            return await client.import_quiz_answer_keys(run_id, req)

    res = _run_coro(go())
    console.print(
        f"[green]✓[/] Imported keys: evaluation={res.run.evaluation_status.value}, "
        f"accuracy={res.run.metrics.accuracy}"
    )


@quiz_app.command("export")
def quiz_export(
    ctx: typer.Context,
    run_id: Annotated[str, typer.Argument(help="Quiz run UUID.")],
    fmt: Annotated[str, typer.Option("--format", "-f", help="json | csv | xlsx | zip")] = "json",
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    local_only: Annotated[bool, typer.Option("--local")] = False,
) -> None:
    """Export quiz results and evidence as JSON, CSV, Excel (.xlsx), or ZIP."""
    state = _root_state(ctx)
    paths = state.agent_paths()
    fmt = fmt.lower()
    if fmt not in ("json", "csv", "xlsx", "zip"):
        raise _abort("--format must be json, csv, xlsx, or zip")

    evidence_dir: Path | None = None
    if local_only:
        store = LocalQuizStore(paths.data_dir)
        run_meta = store.load_run(run_id)
        if run_meta is None:
            raise _abort(f"local run {run_id} not found")
        questions = store.load_questions(run_id)
        results: list[Any] = store.load_results(run_id)
        evidence_dir = Path(run_meta["evidence_dir"])
    else:
        admin = _admin_token()

        async def go() -> Any:
            async with state.client(admin) as client:
                return await client.get_quiz_results(UUID(run_id))

        data = _run_coro(go())
        run_meta = data.run.model_dump(mode="json")
        questions = data.questions
        results = list(data.results)
        local_ev = LocalQuizStore(paths.data_dir).evidence_dir(run_id)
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

    dest = output or Path(f"quiz_{run_id[:8]}.{fmt}")
    dest.write_bytes(raw)
    console.print(f"[green]✓[/] Exported {len(raw)} bytes to {dest}", markup=False)


@quiz_app.command("doctor")
def quiz_doctor(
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
        checks.append(("Moodle targets", "WARN", "none registered yet (ponki quiz targets add)"))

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

    table = Table(title="PonkiOS Quiz Doctor")
    for col in ("Component", "Status", "Detail"):
        table.add_column(col)
    styles = {"OK": "green", "WARN": "yellow", "FAIL": "red"}
    for name, status, detail in checks:
        table.add_row(Text(name), Text(status, style=styles[status]), Text(detail))
    console.print(table)
    if any(s == "FAIL" for _, s, _ in checks):
        raise typer.Exit(1)


# ---------------------------------------------------------------- ponki quiz practice ...


def _practice_service(ctx: typer.Context) -> QuizPracticeService:
    paths = _root_state(ctx).agent_paths()
    return QuizPracticeService(
        paths.data_dir, notes_store=NotesStore(paths.config_dir, paths.data_dir)
    )


@practice_app.command("list")
def quiz_practice_list(ctx: typer.Context) -> None:
    """List pending and completed practice worksheets from local quizzes."""
    svc = _practice_service(ctx)
    listing = svc.list_worksheets()
    items = listing["items"]
    if not items:
        console.print("No local quizzes available for practice yet.")
        return
    table = Table(
        title=(
            f"Practice Worksheets (pending: {listing['pending_count']}, "
            f"completed: {listing['completed_count']}, "
            f"nightly reminder: {listing['nightly_reminder_hour']:02d}:00)"
        )
    )
    for col in ("Run ID", "Quiz", "Target", "Questions", "Status", "Best Score"):
        table.add_column(col)
    for item in items:
        score = (
            f"{item['best_correct']}/{item['best_gradable']} "
            f"({round((item['best_accuracy'] or 0) * 100)}%)"
            if item["best_correct"] is not None and item["best_gradable"]
            else ("manual review" if item["attempts_count"] else "—")
        )
        table.add_row(
            str(item["run_id"])[:12],
            str(item["quiz_id"]),
            Text(str(item["target_slug"])),
            str(item["question_count"]),
            str(item["status"]),
            score,
        )
    console.print(table)


@practice_app.command("export")
def quiz_practice_export(
    ctx: typer.Context,
    run_id: Annotated[
        str, typer.Argument(help="Run ID (or prefix) from: ponki quiz practice list")
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="Output HTML file path.")],
) -> None:
    """Export an offline self-contained HTML practice worksheet with hidden answers."""
    svc = _practice_service(ctx)
    full_id = _resolve_practice_run_id(svc, run_id)
    try:
        html_doc = svc.export_offline_html(full_id)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    output.write_text(html_doc, encoding="utf-8")
    console.print(f"[green]✓[/] Offline practice worksheet written to {output}", markup=False)


@practice_app.command("reset")
def quiz_practice_reset(
    ctx: typer.Context,
    run_id: Annotated[str, typer.Argument(help="Run ID (or prefix) to clear draft answers.")],
) -> None:
    """Clear saved partial draft answers so you can retake a practice from scratch."""
    svc = _practice_service(ctx)
    full_id = _resolve_practice_run_id(svc, run_id)
    try:
        svc.reset_draft(full_id)
    except ConfigurationError as exc:
        raise _abort(str(exc)) from None
    console.print(f"[green]✓[/] Draft cleared for {full_id}. Past scores are kept.")


@practice_app.command("reminder-hour")
def quiz_practice_reminder_hour(
    ctx: typer.Context,
    hour: Annotated[int, typer.Argument(min=0, max=23, help="Local hour (0-23), e.g. 20.")],
) -> None:
    """Set the evening hour (Guatemala local time) for nightly practice reminders."""
    svc = _practice_service(ctx)
    state = svc.practice_store.load()
    svc.practice_store.save(state.model_copy(update={"nightly_reminder_hour": hour}))
    console.print(f"[green]✓[/] Nightly practice reminder hour set to {hour:02d}:00.")


def _resolve_practice_run_id(svc: QuizPracticeService, token: str) -> str:
    low = token.strip().lower()
    for item in svc.list_worksheets()["items"]:
        rid = str(item["run_id"])
        if rid.lower() == low or rid.lower().startswith(low):
            return rid
    raise _abort(f"unknown practice run: {token}")
