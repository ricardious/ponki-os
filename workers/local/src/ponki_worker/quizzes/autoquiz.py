"""Automatic deadline fallback scheduler for Moodle quizzes (ADR-0028 + ADR-0027).

Detects open Moodle quizzes via ``mod_quiz_get_quizzes_by_courses``, verifies live owner
activity via ``mod_quiz_get_user_attempts``, notifies Telegram BEFORE opening any attempt
(allowing ``/cancelarquiz`` or ``/correrquiz``), and executes at most once at
``T - quiz_fallback_minutes`` using the local ``QuizRunner`` so questions automatically land
in ``p:practica`` for the owner's nightly self-assessment.

Never bypasses passwords, Safe Exam Browser, CAPTCHA, or 2FA, and never touches a quiz if
the owner already started or finished an attempt in Moodle.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from ponki_contracts.quizzes import (
    ExecutionStatus,
    QuizJobPayload,
    QuizJobResult,
)
from ponki_worker.academic.alerts import LOCAL
from ponki_worker.academic.autosubmit import (
    AutoSubmitConfig,
    AutoSubmitConfigStore,
    AutoSubmitNotificationInbox,
    course_allowed,
    within_active_hours,
)
from ponki_worker.academic.moodle import MoodleClient, MoodleError
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Course, Snapshot, plain
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.integrations.moodle.session import (
    LocalQuizDefaultsStore,
    MoodleLabTarget,
    MoodleTargetStore,
)
from ponki_worker.quizzes.runner import QuizRunner
from ponki_worker.telegram import Fmt, TelegramSender, clean_course_name

QuizExecFn = Callable[[QuizJobPayload], Awaitable[QuizJobResult]]
ClientFactory = Callable[[], Any]

AutoQuizStatus = Literal[
    "scheduled",
    "running",
    "completed_manual",
    "completed_fallback",
    "cancelled",
    "aborted_owner_activity",
    "rejected",
    "failed",
    "expired",
]


# ---------------------------------------------------------------- models & store


class AutoQuizRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cmid: int
    quiz_instance_id: int
    course_id: int
    course: str
    name: str
    code: str
    trigger_reason: Literal["margin", "short_window", "manual"]
    timeopen: AwareDatetime | None = None
    timeclose: AwareDatetime
    timelimit_seconds: int = 0
    fallback_at: AwareDatetime
    status: AutoQuizStatus = "scheduled"
    run_id: str | None = None
    questions_answered: int = 0
    questions_total: int = 0
    created_at: AwareDatetime
    updated_at: AwareDatetime
    detail: str | None = None
    notified_scheduled: bool = False
    notified_final: bool = False


class AutoQuizState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_seen: dict[str, AwareDatetime] = Field(default_factory=dict)
    quizzes: dict[str, AutoQuizRecord] = Field(default_factory=dict)


class AutoQuizStore:
    """Durable local state for scheduled/executed auto-quizzes (0600)."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "quizzes" / "auto_quiz.json"

    def load(self) -> AutoQuizState:
        try:
            return AutoQuizState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return AutoQuizState()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable") from None

    def save(self, state: AutoQuizState) -> None:
        write_private(self.path, state.model_dump_json(indent=2))

    def find_by_code(self, state: AutoQuizState, token: str) -> AutoQuizRecord | None:
        cleaned = token.strip().lower()
        if not cleaned:
            return None
        if cleaned in state.quizzes:
            return state.quizzes[cleaned]
        for rec in state.quizzes.values():
            if rec.code.lower() == cleaned:
                return rec
        return None


# ---------------------------------------------------------------- live Moodle inspection


def _unix_to_dt(value: object) -> datetime | None:
    return datetime.fromtimestamp(int(value), UTC) if isinstance(value, int) and value > 0 else None


@dataclass(slots=True)
class LiveQuizInfo:
    quiz_instance_id: int
    cmid: int
    course_id: int
    course: str
    name: str
    timeopen: datetime | None
    timeclose: datetime | None
    timelimit_seconds: int
    max_attempts: int
    has_password: bool
    browser_security: str
    user_attempts_count: int
    has_owner_attempt: bool
    problems: list[str] = field(default_factory=list)


def resolve_quiz_target(
    target_store: MoodleTargetStore,
    config: AutoSubmitConfig,
    *,
    site_url: str | None = None,
) -> MoodleLabTarget | None:
    """Resolve the configured local Moodle connection for automatic quiz execution."""
    if config.quiz_target:
        target = target_store.get(config.quiz_target)
        return target if target is not None and target.enabled else None
    targets = [t for t in target_store.list() if t.enabled]
    if not targets:
        return None
    if site_url:
        site_host = (urlparse(site_url).hostname or "").lower()
        matching = [t for t in targets if site_host in t.effective_allowed_hosts()]
        if matching:
            return next((t for t in matching if t.is_default), matching[0])
    return next((t for t in targets if t.is_default), targets[0])


async def fetch_live_quizzes(
    client: MoodleClient, snapshot: Snapshot
) -> list[tuple[Course, dict[str, Any]]]:
    """Fetch open quizzes across active courses in a single Moodle REST call."""
    if not snapshot.courses:
        return []
    params = {f"courseids[{i}]": c.id for i, c in enumerate(snapshot.courses)}
    try:
        data = await client.call("mod_quiz_get_quizzes_by_courses", **params)
    except MoodleError:
        return []
    by_course = {c.id: c for c in snapshot.courses}
    out: list[tuple[Course, dict[str, Any]]] = []
    for raw in data.get("quizzes") or []:
        if not isinstance(raw, dict):
            continue
        cid = raw.get("course")
        if isinstance(cid, int) and cid in by_course:
            out.append((by_course[cid], raw))
    return out


async def fetch_user_quiz_attempts(
    client: MoodleClient, quiz_instance_id: int, user_id: int
) -> list[dict[str, Any]]:
    resp = await client.call(
        "mod_quiz_get_user_attempts",
        quizid=quiz_instance_id,
        userid=user_id,
        status="all",
    )
    return [a for a in (resp.get("attempts") or []) if isinstance(a, dict)]


async def inspect_live_quiz(
    client: MoodleClient,
    user_id: int,
    course: Course,
    raw_quiz: dict[str, Any],
    *,
    target: MoodleLabTarget | None,
    now: datetime,
) -> LiveQuizInfo:
    """Check live attempts and hard rejections before scheduling any automatic quiz."""
    quiz_instance_id = int(raw_quiz["id"])
    cmid = int(raw_quiz["coursemodule"])
    name = plain(raw_quiz.get("name")) or f"Quiz {cmid}"
    timeopen = _unix_to_dt(raw_quiz.get("timeopen"))
    timeclose = _unix_to_dt(raw_quiz.get("timeclose"))
    timelimit_seconds = int(raw_quiz.get("timelimit") or 0)
    max_attempts = int(raw_quiz.get("attempts") or 0)
    has_password = bool(raw_quiz.get("haspassword") or raw_quiz.get("password"))
    browser_security = str(raw_quiz.get("browsersecurity") or "").strip()

    attempts = await fetch_user_quiz_attempts(client, quiz_instance_id, user_id)
    has_owner_attempt = len(attempts) > 0

    problems: list[str] = []
    if has_owner_attempt:
        problems.append("ya tienes un intento iniciado o terminado en Moodle")
    if timeclose is None or timeclose <= now:
        problems.append("el cuestionario no tiene fecha de cierre o ya cerró")
    if timeopen is not None and now < timeopen:
        problems.append("el cuestionario todavía no está abierto")
    if browser_security not in ("", "-"):
        problems.append(f"seguridad de navegador restringida ({browser_security}): no se elude")
    if has_password and (target is None or target.quiz_password_for(str(cmid)) is None):
        problems.append(f"requiere contraseña de cuestionario no guardada localmente (cmid {cmid})")
    if target is None:
        problems.append("no hay una conexión Moodle registrada en `ponki quiz connections`")

    return LiveQuizInfo(
        quiz_instance_id=quiz_instance_id,
        cmid=cmid,
        course_id=course.id,
        course=course.name,
        name=name,
        timeopen=timeopen,
        timeclose=timeclose,
        timelimit_seconds=timelimit_seconds,
        max_attempts=max_attempts,
        has_password=has_password,
        browser_security=browser_security,
        user_attempts_count=len(attempts),
        has_owner_attempt=has_owner_attempt,
        problems=problems,
    )


# ---------------------------------------------------------------- eligibility rules


def record_quiz_first_seen(
    state: AutoQuizState,
    quizzes: list[tuple[Course, dict[str, Any]]],
    now: datetime,
) -> bool:
    changed = False
    for _, raw in quizzes:
        cmid = raw.get("coursemodule")
        timeclose = _unix_to_dt(raw.get("timeclose"))
        if isinstance(cmid, int) and timeclose is not None and timeclose > now:
            key = str(cmid)
            if key not in state.first_seen:
                state.first_seen[key] = now
                changed = True
    cutoff = now - timedelta(days=60)
    stale = [k for k, ts in state.first_seen.items() if ts < cutoff and k not in state.quizzes]
    for k in stale:
        state.first_seen.pop(k, None)
        changed = True
    return changed


def evaluate_quiz_trigger(
    config: AutoSubmitConfig,
    state: AutoQuizState,
    course: Course,
    raw_quiz: dict[str, Any],
    *,
    now: datetime,
) -> Literal["margin", "short_window"] | None:
    """Return trigger reason if an open quiz should be scheduled for fallback now."""
    if not (config.enabled and config.auto_quiz_enabled):
        return None
    if not within_active_hours(config, now):
        return None
    if not course_allowed(config, course):
        return None
    cmid = raw_quiz.get("coursemodule")
    if not isinstance(cmid, int):
        return None
    if str(cmid) in state.quizzes:
        return None
    timeopen = _unix_to_dt(raw_quiz.get("timeopen"))
    timeclose = _unix_to_dt(raw_quiz.get("timeclose"))
    if timeclose is None or timeclose <= now:
        return None
    if timeopen is not None and now < timeopen:
        return None

    remaining = timeclose - now
    if remaining <= timedelta(minutes=config.margin_minutes):
        return "margin"

    first_seen = state.first_seen.get(str(cmid))
    if first_seen is not None:
        initial_window = timeclose - first_seen
        elapsed = now - first_seen
        if initial_window <= timedelta(minutes=config.short_window_minutes) and (
            elapsed >= timedelta(minutes=config.short_window_grace_minutes)
        ):
            return "short_window"
    return None


# ---------------------------------------------------------------- execution


def _when_local(dt: datetime) -> str:
    return dt.astimezone(LOCAL).strftime("%d/%m %H:%M")


def _quiz_code(course_id: int, cmid: int, timeclose: datetime) -> str:
    seed = f"quiz:{course_id}:{cmid}:{int(timeclose.timestamp())}".encode()
    return hashlib.sha256(seed).hexdigest()[:8]


async def execute_scheduled_quiz(
    *,
    client: MoodleClient,
    user_id: int,
    config_dir: Path,
    quiz_store: AutoQuizStore,
    config: AutoSubmitConfig,
    record: AutoQuizRecord,
    mode: Literal["manual", "fallback"],
    run_quiz: QuizExecFn | None = None,
    site_url: str | None = None,
    now: datetime | None = None,
) -> AutoQuizRecord:
    """Re-verify Moodle live and execute the scheduled quiz at most once."""
    now = now or datetime.now(UTC)

    def updated(**changes: Any) -> AutoQuizRecord:
        return record.model_copy(update={"updated_at": now, **changes})

    if record.status != "scheduled":
        return updated(detail=f"el cuestionario ya está en estado {record.status}")

    if now >= record.timeclose:
        return updated(status="expired", detail="el cuestionario ya cerró")

    # 1. Re-check Moodle live: NEVER interfere if owner started or finished an attempt!
    try:
        attempts = await fetch_user_quiz_attempts(client, record.quiz_instance_id, user_id)
    except MoodleError as exc:
        return updated(status="failed", detail=f"no se pudo verificar intentos en vivo: {exc}")

    if attempts:
        return updated(
            status="aborted_owner_activity",
            detail="ya existe un intento tuyo en Moodle; no se abrió ningún intento",
        )

    # 2. Resolve authorized local connection and user defaults.
    target_store = MoodleTargetStore(config_dir)
    target = resolve_quiz_target(target_store, config, site_url=site_url)
    if target is None:
        return updated(
            status="rejected",
            detail="no hay una conexión Moodle configurada en `ponki quiz connections`",
        )

    defaults = LocalQuizDefaultsStore(config_dir).load()
    remaining_ms = max(30_000, int((record.timeclose - now).total_seconds() * 1000) - 15_000)
    limit_ms = record.timelimit_seconds * 1000 if record.timelimit_seconds > 0 else remaining_ms
    exam_timeout_ms = max(30_000, min(remaining_ms, limit_ms, defaults.execution.exam_timeout_ms))

    run_uuid = uuid.uuid4()
    payload = QuizJobPayload(
        quiz_run_id=run_uuid,
        target=target.slug,
        quiz_id=str(record.cmid),
        mode=defaults.mode,
        engine=defaults.engine,
        provider=defaults.provider,
        model=defaults.model,
        execution=defaults.execution.model_copy(update={"exam_timeout_ms": exam_timeout_ms}),
        multimodal=defaults.multimodal,
        metrics=defaults.metrics,
    )

    # 3. Persist "running" BEFORE executing so a crash can never double-start an attempt.
    state = quiz_store.load()
    state.quizzes[str(record.cmid)] = updated(status="running", run_id=str(run_uuid))
    quiz_store.save(state)

    async def _default_run(job_payload: QuizJobPayload) -> QuizJobResult:
        runner = QuizRunner(config_dir=config_dir, data_dir=quiz_store.path.parent.parent)
        return await runner.execute(job_payload)

    executor = run_quiz or _default_run
    try:
        result = await executor(payload)
    except Exception as exc:
        return updated(
            status="failed",
            run_id=str(run_uuid),
            detail=f"error al ejecutar cuestionario: {exc}",
        )

    if result.execution_status in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED):
        final_status: AutoQuizStatus = (
            "completed_manual" if mode == "manual" else "completed_fallback"
        )
        detail = (
            f"{result.questions_answered}/{result.questions_total} preguntas respondidas "
            f"({result.execution_status.value})"
        )
    else:
        final_status = "failed"
        detail = f"estado final: {result.execution_status.value}"

    return updated(
        status=final_status,
        run_id=str(result.quiz_run_id or run_uuid),
        questions_answered=result.questions_answered,
        questions_total=result.questions_total,
        detail=detail,
    )


# ---------------------------------------------------------------- Telegram formatting


def format_quiz_scheduled_message(record: AutoQuizRecord, *, html: bool = True) -> str:
    fmt = Fmt(html=html)
    course = clean_course_name(record.course)
    limit = f"{record.timelimit_seconds // 60} min" if record.timelimit_seconds else "sin límite"
    return "\n\n".join(
        [
            f"⏱️ {fmt.b('Cuestionario próximo a cerrar')} {fmt.code(record.code)}",
            f"• Curso: {fmt.b(course)}\n"
            f"• Cuestionario: {fmt.esc(record.name)} (cmid {record.cmid})\n"
            f"• Cierre: {fmt.b(_when_local(record.timeclose))} · Límite: {limit}\n"
            f"• Respaldo automático: {fmt.b(_when_local(record.fallback_at))}",
            "Aún no abrí ningún intento en Moodle. Si lo vas a contestar tú, cancélalo; "
            "si no, PonkiOS lo ejecutará a la hora de respaldo y te dejará las preguntas en "
            f"{fmt.code('p:practica')} para esta noche.",
            f"{fmt.code(f'/cancelarquiz {record.code}')} — cancelar respaldo automático\n"
            f"{fmt.code(f'/correrquiz {record.code}')} — ejecutar ahora mismo",
        ]
    )


def format_quiz_result_message(
    record: AutoQuizRecord, *, mode: Literal["manual", "fallback"], html: bool = True
) -> str:
    fmt = Fmt(html=html)
    course = clean_course_name(record.course)
    if record.status in ("completed_manual", "completed_fallback"):
        title = (
            "Cuestionario de respaldo completado"
            if mode == "fallback"
            else "Cuestionario ejecutado"
        )
        icon = "✅"
        tail = (
            f"Esta noche contesta tú mismo las mismas preguntas en la web "
            f"({fmt.code('p:practica')}) o aquí con {fmt.code('/practicar')}."
        )
    elif record.status == "aborted_owner_activity":
        title = "Respaldo cancelado (ya hay intento tuyo)"
        icon = "🛡️"
        tail = "No se abrió ningún intento adicional en Moodle."
    else:
        title = "No se pudo completar el cuestionario"
        icon = "❌"
        tail = "Revisa tu conexión Moodle o la contraseña del cuestionario en tu PC."
    return "\n\n".join(
        [
            f"{icon} {fmt.b(title)} {fmt.code(record.code)}",
            f"• Curso: {fmt.b(course)}\n"
            f"• Cuestionario: {fmt.esc(record.name)}\n"
            f"• Detalle: {fmt.esc(record.detail or record.status)}",
            tail,
        ]
    )


# ---------------------------------------------------------------- tick coordinator


@dataclass(slots=True)
class QuizTickSummary:
    scheduled: list[AutoQuizRecord] = field(default_factory=list)
    executed_fallback: list[AutoQuizRecord] = field(default_factory=list)
    aborted: list[AutoQuizRecord] = field(default_factory=list)
    rejected: list[AutoQuizRecord] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    would_trigger: list[tuple[int, str, str]] = field(default_factory=list)


class AutoQuizCoordinator:
    """Runs one idempotent ADR-0028 quiz cycle: T-10min fallbacks first, then new detections."""

    def __init__(
        self,
        *,
        config_dir: Path,
        config_store: AutoSubmitConfigStore,
        quiz_store: AutoQuizStore,
        inbox: AutoSubmitNotificationInbox | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.config_store = config_store
        self.quiz_store = quiz_store
        self.inbox = inbox

    async def tick(
        self,
        *,
        client: MoodleClient | None = None,
        user_id: int | None = None,
        snapshot: Snapshot,
        run_quiz: QuizExecFn | None = None,
        site_url: str | None = None,
        now: datetime | None = None,
        dry_run: bool = False,
        sender: TelegramSender | None = None,
    ) -> QuizTickSummary:
        now = now or datetime.now(UTC)
        config = self.config_store.load()
        state = self.quiz_store.load()
        summary = QuizTickSummary()
        mutated = False

        if not (config.enabled and config.auto_quiz_enabled):
            return summary

        # 1. Process scheduled quizzes that reached T - quiz_fallback_minutes.
        for key, rec in list(state.quizzes.items()):
            if rec.status != "scheduled":
                continue
            if now >= rec.timeclose:
                state.quizzes[key] = rec.model_copy(
                    update={"status": "expired", "updated_at": now, "detail": "deadline passed"}
                )
                mutated = True
                continue
            if now >= rec.fallback_at:
                if dry_run:
                    summary.would_trigger.append((rec.cmid, rec.name, "quiz_fallback"))
                    continue
                if client is None or user_id is None:
                    raise ConfigurationError("Moodle session required for quiz fallback")
                done = await execute_scheduled_quiz(
                    client=client,
                    user_id=user_id,
                    config_dir=self.config_dir,
                    quiz_store=self.quiz_store,
                    config=config,
                    record=rec,
                    mode="fallback",
                    run_quiz=run_quiz,
                    site_url=site_url,
                    now=now,
                )
                # Reload state in case execute_scheduled_quiz saved "running"
                state = self.quiz_store.load()
                done = done.model_copy(update={"notified_final": True})
                state.quizzes[key] = done
                mutated = True
                if done.status == "completed_fallback":
                    summary.executed_fallback.append(done)
                elif done.status == "aborted_owner_activity":
                    summary.aborted.append(done)
                elif done.status == "rejected":
                    summary.rejected.append(done)
                else:
                    summary.failed.append(f"quiz#{done.cmid}: {done.detail}")
                await self._notify(
                    format_quiz_result_message(done, mode="fallback", html=True),
                    sender=sender,
                )

        # 2. Discover live quizzes matching Rule A (margin) or Rule B (short window + grace).
        if client is None or user_id is None:
            if mutated and not dry_run:
                self.quiz_store.save(state)
            return summary

        live_quizzes = await fetch_live_quizzes(client, snapshot)
        if record_quiz_first_seen(state, live_quizzes, now):
            mutated = True

        target = resolve_quiz_target(MoodleTargetStore(self.config_dir), config, site_url=site_url)
        for course, raw in live_quizzes:
            reason = evaluate_quiz_trigger(config, state, course, raw, now=now)
            if reason is None:
                continue
            cmid = int(raw["coursemodule"])
            qname = plain(raw.get("name")) or f"Quiz {cmid}"
            if dry_run:
                summary.would_trigger.append((cmid, qname, f"quiz_{reason}"))
                continue

            info = await inspect_live_quiz(client, user_id, course, raw, target=target, now=now)
            close_dt = info.timeclose or (now + timedelta(minutes=config.margin_minutes))
            fallback_at = close_dt - timedelta(minutes=config.quiz_fallback_minutes)
            short_code = _quiz_code(course.id, info.cmid, close_dt)

            if info.problems:
                status: AutoQuizStatus = (
                    "aborted_owner_activity" if info.has_owner_attempt else "rejected"
                )
                rec = AutoQuizRecord(
                    cmid=info.cmid,
                    quiz_instance_id=info.quiz_instance_id,
                    course_id=course.id,
                    course=course.name,
                    name=info.name,
                    code=short_code,
                    trigger_reason=reason,
                    timeopen=info.timeopen,
                    timeclose=close_dt,
                    timelimit_seconds=info.timelimit_seconds,
                    fallback_at=fallback_at,
                    status=status,
                    created_at=now,
                    updated_at=now,
                    detail="; ".join(info.problems),
                )
                state.quizzes[str(info.cmid)] = rec
                mutated = True
                if status == "aborted_owner_activity":
                    summary.aborted.append(rec)
                else:
                    summary.rejected.append(rec)
                continue

            rec = AutoQuizRecord(
                cmid=info.cmid,
                quiz_instance_id=info.quiz_instance_id,
                course_id=course.id,
                course=course.name,
                name=info.name,
                code=short_code,
                trigger_reason=reason,
                timeopen=info.timeopen,
                timeclose=close_dt,
                timelimit_seconds=info.timelimit_seconds,
                fallback_at=fallback_at,
                status="scheduled",
                created_at=now,
                updated_at=now,
                notified_scheduled=True,
            )
            state.quizzes[str(info.cmid)] = rec
            mutated = True
            summary.scheduled.append(rec)
            await self._notify(format_quiz_scheduled_message(rec, html=True), sender=sender)

        if mutated and not dry_run:
            self.quiz_store.save(state)
        return summary

    async def _notify(self, text: str, *, sender: TelegramSender | None) -> None:
        if sender is not None:
            await sender.send(text, html=True)
        elif self.inbox is not None:
            self.inbox.push(text)


# ---------------------------------------------------------------- Telegram controller


class AutoQuizTelegramController:
    """Deterministic Telegram commands: /quizzespendientes, /cancelarquiz, /correrquiz."""

    COMMANDS = frozenset({"/quizzespendientes", "/cancelarquiz", "/correrquiz"})

    def __init__(
        self,
        *,
        config_dir: Path,
        config_store: AutoSubmitConfigStore,
        quiz_store: AutoQuizStore,
        client_factory: ClientFactory | None = None,
        run_quiz: QuizExecFn | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.config_dir = config_dir
        self.config_store = config_store
        self.quiz_store = quiz_store
        self.client_factory = client_factory
        self.run_quiz = run_quiz
        self.now = now

    async def handle_command(self, text: str, *, html: bool = True) -> str:
        parts = text.strip().split()
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/quizzespendientes":
            return self._list(html=html)
        if cmd == "/cancelarquiz":
            return self._cancel(arg, html=html)
        if cmd == "/correrquiz":
            return await self._run_now(arg, html=html)
        return f"Comando no reconocido: {Fmt(html=html).code(cmd)}."

    def _list(self, *, html: bool) -> str:
        fmt = Fmt(html=html)
        state = self.quiz_store.load()
        scheduled = [r for r in state.quizzes.values() if r.status == "scheduled"]
        recent = sorted(state.quizzes.values(), key=lambda r: r.updated_at, reverse=True)[:5]
        if not scheduled and not recent:
            return "✅ No hay cuestionarios programados para respaldo automático."
        blocks: list[str] = []
        if scheduled:
            blocks.append(f"⏱️ {fmt.b('Cuestionarios programados')} ({len(scheduled)})")
            for rec in sorted(scheduled, key=lambda r: r.timeclose):
                blocks.append(
                    f"• {fmt.code(rec.code)} — {fmt.b(clean_course_name(rec.course))}\n"
                    f"  {fmt.esc(rec.name)}\n"
                    f"  Cierre: {_when_local(rec.timeclose)} · "
                    f"Respaldo: {_when_local(rec.fallback_at)}\n"
                    f"  {fmt.code(f'/cancelarquiz {rec.code}')} · "
                    f"{fmt.code(f'/correrquiz {rec.code}')}"
                )
        else:
            blocks.append("📋 No hay cuestionarios pendientes. Recientes:")
            for rec in recent:
                blocks.append(f"• {fmt.code(rec.code)} — {fmt.esc(rec.name)} ({fmt.b(rec.status)})")
        return "\n\n".join(blocks)

    def _cancel(self, ref: str, *, html: bool) -> str:
        fmt = Fmt(html=html)
        if not ref:
            return f"Indica el código: {fmt.code('/cancelarquiz <CÓDIGO>')}."
        state = self.quiz_store.load()
        rec = self.quiz_store.find_by_code(state, ref)
        if rec is None:
            return f"No encontré ningún cuestionario programado con código {fmt.code(ref)}."
        if rec.status != "scheduled":
            return f"Ese cuestionario ya está en estado {fmt.b(rec.status)}: no hice nada."
        state.quizzes[str(rec.cmid)] = rec.model_copy(
            update={
                "status": "cancelled",
                "updated_at": self.now(),
                "detail": "Cancelado por el propietario desde Telegram",
            }
        )
        self.quiz_store.save(state)
        return (
            f"🛑 Respaldo automático cancelado para {fmt.b(rec.name)} ({fmt.code(rec.code)}).\n"
            "No se abrirá ningún intento en Moodle."
        )

    async def _run_now(self, ref: str, *, html: bool) -> str:
        fmt = Fmt(html=html)
        if not ref:
            return f"Indica el código: {fmt.code('/correrquiz <CÓDIGO>')}."
        state = self.quiz_store.load()
        rec = self.quiz_store.find_by_code(state, ref)
        if rec is None:
            return f"No encontré ningún cuestionario programado con código {fmt.code(ref)}."
        if rec.status != "scheduled":
            return f"Ese cuestionario ya está en estado {fmt.b(rec.status)}: no hice nada."
        if self.client_factory is None:
            return "No hay sesión de UEDi configurada en la PC."
        config = self.config_store.load()
        try:
            async with self.client_factory() as (client, user_id, site_url):
                done = await execute_scheduled_quiz(
                    client=client,
                    user_id=user_id,
                    config_dir=self.config_dir,
                    quiz_store=self.quiz_store,
                    config=config,
                    record=rec,
                    mode="manual",
                    run_quiz=self.run_quiz,
                    site_url=site_url,
                    now=self.now(),
                )
        except PonkiError as exc:
            return f"⚠️ No pude ejecutar {fmt.code(rec.code)}: {fmt.esc(exc)}"
        fresh = self.quiz_store.load()
        fresh.quizzes[str(rec.cmid)] = done.model_copy(update={"notified_final": True})
        self.quiz_store.save(fresh)
        return format_quiz_result_message(done, mode="manual", html=html)
