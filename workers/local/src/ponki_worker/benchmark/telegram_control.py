"""Telegram control plane for Moodle AI Benchmark Engine (integrated into existing Bot).

Does NOT create a separate bot or duplicate messaging logic. Telegram acts strictly as
control interface: all executions are queued as jobs through FastAPI/PostgreSQL and run
on the local Worker. Never transmits Moodle passwords, cookies, or tokens.
"""

import json
import os
import re
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from ponki_contracts.benchmarks import (
    AIProviderName,
    BenchmarkCompareResponse,
    BenchmarkCreateRequest,
    BenchmarkEngine,
    BenchmarkExecutionConfig,
    BenchmarkMode,
    BenchmarkMultimodalConfig,
    BenchmarkResolveUrlResponse,
    BenchmarkResultsResponse,
    BenchmarkRunView,
    BenchmarkSyncGradesResponse,
    BenchmarkTargetView,
    BenchmarkUserDefaults,
    BenchmarkUserDefaultsUpdateRequest,
    EvaluationStatus,
    MultimodalMode,
)
from ponki_contracts.moodle_url import (
    MoodleQuizPageKind,
    MoodleUrlError,
    extract_moodle_urls,
    parse_moodle_quiz_url,
    select_target_for_url,
)
from ponki_worker.academic.session import write_private
from ponki_worker.benchmark.exporter import export_csv_bytes, export_json_bytes
from ponki_worker.errors import PonkiError
from ponki_worker.telegram import Fmt, TelegramSender

# Natural language intent trigger (Spanish & English)
_NL_BENCH_TRIGGER = re.compile(
    r"\b(benchmark|bench|evalua(?:r|ci[oó]n)\s+(?:ia|modelo|moodle|quiz|cuestionario))\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class TelegramReply:
    text: str
    reply_markup: dict[str, Any] | None = None
    document: tuple[str, bytes, str, str] | None = None  # (filename, data, mime, caption)


@dataclass(slots=True)
class BenchmarkDraft:
    target: str | None = None
    quiz_id: str | None = None
    mode: BenchmarkMode = BenchmarkMode.DIRECT
    provider: AIProviderName = AIProviderName.OPENAI
    model: str = "gpt-4o-mini"
    question_timeout_ms: int = 15_000
    exam_timeout_ms: int = 600_000
    multimodal_enabled: bool = True


@dataclass(slots=True)
class BenchmarkApiBridge:
    """Async callbacks bound to the owner's authorized API client."""

    list_targets: Callable[[], Awaitable[list[BenchmarkTargetView]]]
    create_benchmark: Callable[[BenchmarkCreateRequest], Awaitable[BenchmarkRunView]]
    list_benchmarks: Callable[[], Awaitable[list[BenchmarkRunView]]]
    get_benchmark: Callable[[UUID], Awaitable[BenchmarkRunView]]
    cancel_benchmark: Callable[[UUID, str | None], Awaitable[BenchmarkRunView]]
    get_results: Callable[[UUID], Awaitable[BenchmarkResultsResponse]]
    compare: Callable[[str | None], Awaitable[BenchmarkCompareResponse]]
    sync_grades: Callable[[UUID], Awaitable[BenchmarkSyncGradesResponse]]
    get_defaults: Callable[[], Awaitable[BenchmarkUserDefaults]] | None = None
    update_defaults: (
        Callable[[BenchmarkUserDefaultsUpdateRequest], Awaitable[BenchmarkUserDefaults]] | None
    ) = None
    resolve_url: Callable[[str], Awaitable[BenchmarkResolveUrlResponse]] | None = None
    poke_worker: Callable[[], None] | None = None


class BenchmarkNotificationInbox:
    """Durable local queue connecting local Worker benchmark events to ``Bot.announce()``."""

    def __init__(self, data_dir: Path) -> None:
        self.directory = data_dir / "benchmarks" / "notifications"

    def push(self, kind: str, payload: dict[str, Any]) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = f"{uuid.uuid4().hex}.json"
        path = self.directory / name
        write_private(path, json.dumps({"kind": kind, "payload": payload}, ensure_ascii=False))
        return path

    def pending(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted(self.directory.glob("*.json"), key=lambda p: p.stat().st_mtime)

    def read(self, path: Path) -> dict[str, Any] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def done(self, path: Path) -> None:
        with suppress(OSError):
            os.unlink(path)


def run_inline_keyboard(
    run_id: str, *, include_cancel: bool = False, include_sync: bool = True
) -> dict[str, Any]:
    short = run_id[:8]
    row1 = [
        {"text": "🔄 Estado", "callback_data": f"bench:st:{short}"},
        {"text": "📊 Resultados", "callback_data": f"bench:res:{short}"},
    ]
    if include_cancel:
        row1.append({"text": "🛑 Cancelar", "callback_data": f"bench:cx:{short}"})
    row2 = [
        {"text": "📥 JSON", "callback_data": f"bench:expj:{short}"},
        {"text": "📥 CSV", "callback_data": f"bench:expc:{short}"},
    ]
    if include_sync:
        row2.append({"text": "🎓 Sync notas", "callback_data": f"bench:sync:{short}"})
    return {"inline_keyboard": [row1, row2]}


def format_progress_notification(payload: dict[str, Any], *, html: bool = True) -> str:
    fmt = Fmt(html=html)
    run_id = str(payload.get("run_id") or "")[:8]
    return (
        f"⏱️ {fmt.b('Progreso de benchmark')} {fmt.code(run_id)}\n"
        f"• Quiz: {fmt.esc(payload.get('quiz_id', '—'))} · "
        f"Modelo: {fmt.code(payload.get('model', '—'))}\n"
        f"• Pregunta actual: {fmt.b(payload.get('current_question', 0))} · "
        f"Respondidas: {fmt.b(payload.get('answered', 0))} · "
        f"Timeouts: {fmt.b(payload.get('timeouts', 0))} · "
        f"Errores: {fmt.b(payload.get('errors', 0))}"
    )


def format_execution_finished_notification(
    payload: dict[str, Any], *, html: bool = True
) -> tuple[str, dict[str, Any]]:
    fmt = Fmt(html=html)
    run_id = str(payload.get("run_id") or "")
    metrics = payload.get("metrics") or {}
    exec_st = str(payload.get("execution_status") or "completed")
    eval_st = str(payload.get("evaluation_status") or "pending")
    answered = metrics.get("answered", 0)
    total = metrics.get("total_questions", 0)
    p50 = metrics.get("p50_ms")
    p50_str = f"{p50:.0f} ms" if isinstance(p50, (int, float)) else "—"
    eval_note = (
        "Calificación diferida pendiente: puedes sincronizar notas más tarde "
        "o calificar en el dashboard."
        if eval_st in ("pending", "unavailable")
        else f"Estado de evaluación: {eval_st}."
    )
    text = (
        f"🏁 {fmt.b('Ejecución de benchmark finalizada')} {fmt.code(run_id[:8])}\n"
        f"• Target: {fmt.code(payload.get('target', '—'))} · "
        f"Quiz: {fmt.code(payload.get('quiz_id', '—'))}\n"
        f"• Modo: {fmt.b(payload.get('mode', '—'))} · "
        f"{fmt.code(payload.get('provider', '—'))} / {fmt.code(payload.get('model', '—'))}\n"
        f"• Ejecución: {fmt.b(exec_st)} · Evaluación: {fmt.b(eval_st)}\n"
        f"• Respondidas: {fmt.b(f'{answered}/{total}')} · Latencia p50: {fmt.b(p50_str)}\n"
        f"{fmt.i(eval_note)}"
    )
    kb = run_inline_keyboard(run_id, include_cancel=False, include_sync=eval_st != "graded")
    return text, kb


def format_evaluation_completed_notification(
    payload: dict[str, Any], *, html: bool = True
) -> tuple[str, dict[str, Any]]:
    fmt = Fmt(html=html)
    run_id = str(payload.get("run_id") or "")
    metrics = payload.get("metrics") or {}
    acc = metrics.get("accuracy")
    acc_str = f"{acc * 100:.1f}%" if isinstance(acc, (int, float)) else "—"
    score = metrics.get("total_score")
    max_s = metrics.get("max_score")
    score_str = (
        f"{score:g}/{max_s:g}"
        if isinstance(score, (int, float)) and isinstance(max_s, (int, float))
        else "—"
    )
    text = (
        f"🎓 {fmt.b('Evaluación de benchmark completada')} {fmt.code(run_id[:8])}\n"
        f"• Target: {fmt.code(payload.get('target', '—'))} · "
        f"Quiz: {fmt.code(payload.get('quiz_id', '—'))}\n"
        f"• Modelo: {fmt.code(payload.get('provider', '—'))} / "
        f"{fmt.code(payload.get('model', '—'))}\n"
        f"• Estado evaluación: {fmt.b(payload.get('evaluation_status', 'graded'))}\n"
        f"• Precisión: {fmt.b(acc_str)} · Nota: {fmt.b(score_str)} · "
        f"Calificadas: {fmt.b(metrics.get('graded_questions', 0))}"
    )
    kb = run_inline_keyboard(run_id, include_cancel=False, include_sync=False)
    return text, kb


def format_manual_auth_notification(
    payload: dict[str, Any], *, html: bool = True
) -> tuple[str, dict[str, Any]]:
    fmt = Fmt(html=html)
    target = str(payload.get("target") or "—")
    status = str(payload.get("status") or "awaiting_manual_auth")
    detail = str(payload.get("detail") or "Se requiere intervención manual (SSO / 2FA / sesión).")
    quiz_id = payload.get("quiz_id")
    hint = (
        f"Guarda la contraseña local con: ponki benchmark targets quiz-password {target} {quiz_id}"
        if quiz_id
        else f"Autentica en tu PC local con: ponki benchmark targets login {target}"
    )
    text = (
        f"🔐 {fmt.b('Intervención manual requerida en Moodle')}\n"
        f"• Conexión: {fmt.code(target)} · Estado: {fmt.b(status)}\n"
        f"• Motivo: {fmt.esc(detail)}\n"
        f"{fmt.i(hint)}\n"
        f"{fmt.i('Nunca envíes contraseñas, cookies ni códigos 2FA por Telegram.')}"
    )
    kb = {
        "inline_keyboard": [
            [{"text": "🔌 Ver conexiones Moodle", "callback_data": "bench:targets"}]
        ]
    }
    return text, kb


def _extract_nl_options(text: str) -> dict[str, Any]:
    """Extract optional execution/model overrides from natural language (None when omitted)."""
    low = text.casefold()
    mm = re.search(r"(?:modo|mode)\s+(directo?|mcp|browser|navegador)\b", text, re.IGNORECASE)
    if mm is None:
        mm = re.search(r"\b(directo?|mcp|browser|navegador)\b", text, re.IGNORECASE)
    parsed_mode: str | None = None
    if mm:
        raw_mode = mm.group(1).lower()
        if raw_mode in ("direct", "directo"):
            parsed_mode = "direct"
        elif raw_mode in ("browser", "navegador"):
            parsed_mode = "browser"
        else:
            parsed_mode = raw_mode
    mp = re.search(
        r"(?:proveedor|provider|con|usa|usando)?\s*\b(openai|ollama|opencode|codex)\b",
        text,
        re.IGNORECASE,
    )
    mmodel = re.search(
        r"(?:modelo|model|openai|ollama|opencode|codex)\s+([a-zA-Z0-9._:/-]{2,80})",
        text,
        re.IGNORECASE,
    )
    mqt = re.search(
        r"(?:timeout|pregunta|tiempo|m[aá]ximo|max)\s+(?:de\s+)?(\d+)\s*"
        r"(ms|milisegundos?|s|seg(?:undos?)?)?(?:\s+por\s+pregunta)?",
        text,
        re.IGNORECASE,
    )
    if mqt is None:
        mqt = re.search(
            r"\b(\d+)\s*(ms|milisegundos?|s|seg(?:undos?)?)\s*(?:por\s+pregunta|/\s*pregunta)",
            text,
            re.IGNORECASE,
        )
    met = re.search(
        r"(?:examen|global|exam)\s+(?:de\s+)?(\d+)\s*(ms|s|seg(?:undos?)?|m|min(?:utos?)?)?",
        text,
        re.IGNORECASE,
    )

    q_ms: int | None = None
    if mqt:
        val = int(mqt.group(1))
        q_unit = (mqt.group(2) or "s").lower()
        q_ms = max(250, val if q_unit.startswith(("ms", "miliseg")) else val * 1000)
    e_ms: int | None = None
    if met:
        val = int(met.group(1))
        unit = (met.group(2) or "s").lower()
        if unit.startswith("ms"):
            e_ms = max(1_000, val)
        elif unit.startswith("m"):
            e_ms = max(1_000, val * 60_000)
        else:
            e_ms = max(1_000, val * 1000)

    mm_off = any(
        phrase in low
        for phrase in (
            "sin imagen",
            "sin imágenes",
            "sin imagenes",
            "multimodal off",
            "solo texto",
            "text only",
        )
    )
    mm_on = any(phrase in low for phrase in ("multimodal on", "con imagen", "con imágenes"))
    mm_enabled: bool | None = False if mm_off else (True if mm_on else None)

    model_name: str | None = None
    if mmodel:
        cand = mmodel.group(1)
        if cand.lower() not in (
            "direct",
            "directo",
            "mcp",
            "browser",
            "navegador",
            "en",
            "quiz",
            "timeout",
            "modo",
            "mode",
            "sin",
            "con",
            "maximo",
            "máximo",
            "por",
            "pregunta",
        ):
            model_name = cand

    return {
        "mode": parsed_mode,
        "provider": mp.group(1).lower() if mp else None,
        "model": model_name,
        "question_timeout_ms": q_ms,
        "exam_timeout_ms": e_ms,
        "multimodal_enabled": mm_enabled,
    }


def parse_natural_benchmark_request(text: str) -> dict[str, Any] | None:
    """Parse Moodle URLs and natural-language Spanish/English benchmark control requests."""
    urls = extract_moodle_urls(text)
    if urls:
        first_url = urls[0]
        remainder = text.replace(first_url, " ").strip()
        rem_low = remainder.casefold()
        if any(w in rem_low for w in ("sincroniz", "sync", "calific", "notas", "result")):
            return {"intent": "url_sync_grades", "moodle_url": first_url}
        opts = _extract_nl_options(remainder)
        return {
            "intent": "create_url",
            "moodle_url": first_url,
            **opts,
        }

    if not _NL_BENCH_TRIGGER.search(text):
        return None
    low = text.casefold()

    if any(w in low for w in ("cancel", "deten", "parar", "abort")):
        m = re.search(r"\b([0-9a-f]{8}(?:-[0-9a-f-]{28})?)\b", low)
        return {"intent": "cancel", "run_ref": m.group(1) if m else None}

    if any(w in low for w in ("compar", "ranking", "versus", " vs ")):
        mq = re.search(r"(?:quiz|cuestionario|examen)\s*#?\s*([a-z0-9._-]+)", low)
        return {"intent": "compare", "quiz_id": mq.group(1) if mq else None}

    if any(w in low for w in ("export", "descarg", "csv", "json")):
        fmt = "csv" if "csv" in low else "json"
        m = re.search(r"\b([0-9a-f]{8}(?:-[0-9a-f-]{28})?)\b", low)
        return {"intent": "export", "run_ref": m.group(1) if m else None, "format": fmt}

    if any(w in low for w in ("sincroniz", "sync", "calific", "notas")):
        m = re.search(r"\b([0-9a-f]{8}(?:-[0-9a-f-]{28})?)\b", low)
        return {"intent": "sync_grades", "run_ref": m.group(1) if m else None}

    if any(w in low for w in ("estado", "status", "progreso", "como va", "cómo va")):
        m = re.search(r"\b([0-9a-f]{8}(?:-[0-9a-f-]{28})?)\b", low)
        return {"intent": "status", "run_ref": m.group(1) if m else None}

    if any(w in low for w in ("result", "métric", "metric")):
        m = re.search(r"\b([0-9a-f]{8}(?:-[0-9a-f-]{28})?)\b", low)
        return {"intent": "results", "run_ref": m.group(1) if m else None}

    if any(w in low for w in ("crea", "corre", "ejecut", "inici", "lanz", "run", "start", "nuevo")):
        mq = re.search(r"(?:quiz|cuestionario|examen)\s*#?\s*([a-z0-9._-]+)", text, re.IGNORECASE)
        mt = re.search(r"(?:en|target|moodle)\s+([a-z0-9][a-z0-9_-]{1,40})", text, re.IGNORECASE)
        opts = _extract_nl_options(text)
        return {
            "intent": "create",
            "target": mt.group(1).lower() if mt else None,
            "quiz_id": mq.group(1) if mq else None,
            "mode": opts["mode"] or "direct",
            "provider": opts["provider"] or "openai",
            "model": opts["model"] or "gpt-4o-mini",
            "question_timeout_ms": opts["question_timeout_ms"] or 15_000,
            "exam_timeout_ms": opts["exam_timeout_ms"] or 600_000,
            "multimodal_enabled": (
                True if opts["multimodal_enabled"] is None else opts["multimodal_enabled"]
            ),
        }
    return None


@dataclass
class BenchmarkTelegramController:
    """Integrates benchmark commands, natural language, inline buttons & exports into ``Bot``."""

    api: BenchmarkApiBridge
    inbox: BenchmarkNotificationInbox | None = None
    _draft: BenchmarkDraft = field(default_factory=BenchmarkDraft)
    _known_runs: dict[str, UUID] = field(default_factory=dict)
    _pending_url_choice: dict[str, Any] | None = None

    def _remember_run(self, run: BenchmarkRunView) -> str:
        short = str(run.id)[:8]
        self._known_runs[short] = run.id
        self._known_runs[str(run.id)] = run.id
        return short

    async def _resolve_run_id(self, ref: str | None) -> UUID | None:
        if ref:
            cleaned = ref.strip().lower()
            if cleaned in self._known_runs:
                return self._known_runs[cleaned]
            try:
                return UUID(cleaned)
            except ValueError:
                pass
        runs = await self.api.list_benchmarks()
        for r in runs:
            short = self._remember_run(r)
            if ref and (short == ref.strip().lower() or str(r.id).startswith(ref.strip().lower())):
                return r.id
        return runs[0].id if (not ref and runs) else None

    async def flush_notifications(self, sender: TelegramSender) -> None:
        if self.inbox is None:
            return
        for path in self.inbox.pending():
            item = self.inbox.read(path)
            if item is None:
                self.inbox.done(path)
                continue
            kind = str(item.get("kind") or "")
            payload = item.get("payload") or {}
            try:
                if kind == "progress":
                    await sender.send(
                        format_progress_notification(payload, html=True), html=True, silent=True
                    )
                elif kind == "execution_finished":
                    text, kb = format_execution_finished_notification(payload, html=True)
                    await sender.send(text, html=True, reply_markup=kb)
                elif kind == "evaluation_completed":
                    text, kb = format_evaluation_completed_notification(payload, html=True)
                    await sender.send(text, html=True, reply_markup=kb)
                elif kind == "manual_auth_required":
                    text, kb = format_manual_auth_notification(payload, html=True)
                    await sender.send(text, html=True, reply_markup=kb)
            except PonkiError:
                return
            self.inbox.done(path)

    async def handle_command(self, text: str, *, html: bool = True) -> TelegramReply:
        fmt = Fmt(html=html)
        parts = text.strip().split()
        sub = parts[1].lower() if len(parts) > 1 else "menu"
        args = parts[2:]

        if len(parts) > 1 and extract_moodle_urls(parts[1]):
            rest = " ".join(parts[2:])
            opts = _extract_nl_options(rest)
            return await self._create_from_url(
                moodle_url=parts[1],
                mode=BenchmarkMode(opts["mode"]) if opts["mode"] else None,
                provider=AIProviderName(opts["provider"]) if opts["provider"] else None,
                model=opts["model"],
                q_timeout_ms=opts["question_timeout_ms"],
                exam_timeout_ms=opts["exam_timeout_ms"],
                multimodal_enabled=opts["multimodal_enabled"],
                html=html,
            )

        if sub in ("menu", "ayuda", "help"):
            return await self._menu(html=html)
        if sub in ("targets", "moodles", "conexiones", "connections"):
            return await self._list_targets(html=html)
        if sub in ("defaults", "config", "predeterminado"):
            return await self._cmd_defaults(args, html=html)
        if sub in ("crear", "create", "nuevo", "run"):
            return await self._cmd_create(args, html=html)
        if sub in ("estado", "status", "lista", "list"):
            return await self._cmd_status(args[0] if args else None, html=html)
        if sub in ("cancelar", "cancel"):
            return await self._cmd_cancel(args[0] if args else None, html=html)
        if sub in ("resultados", "results"):
            return await self._cmd_results(args[0] if args else None, html=html)
        if sub in ("comparar", "compare"):
            return await self._cmd_compare(args[0] if args else None, html=html)
        if sub in ("exportar", "export"):
            run_ref = args[0] if args else None
            export_fmt = args[1].lower() if len(args) > 1 else "json"
            return await self._cmd_export(run_ref, export_fmt, html=html)
        if sub in ("calificar", "sync", "notas"):
            return await self._cmd_sync_grades(args[0] if args else None, html=html)
        return TelegramReply(
            text=(
                f"Subcomando desconocido {fmt.code(sub)}. "
                f"Usa {fmt.code('/bench')} para ver opciones."
            )
        )

    async def try_natural_language(self, text: str, *, html: bool = True) -> TelegramReply | None:
        parsed = parse_natural_benchmark_request(text)
        if parsed is None:
            return None
        intent = parsed["intent"]
        if intent == "create_url":
            return await self._create_from_url(
                moodle_url=str(parsed["moodle_url"]),
                mode=BenchmarkMode(parsed["mode"]) if parsed.get("mode") else None,
                provider=AIProviderName(parsed["provider"]) if parsed.get("provider") else None,
                model=parsed.get("model"),
                q_timeout_ms=parsed.get("question_timeout_ms"),
                exam_timeout_ms=parsed.get("exam_timeout_ms"),
                multimodal_enabled=parsed.get("multimodal_enabled"),
                html=html,
            )
        if intent == "url_sync_grades":
            return await self._sync_grades_from_url(str(parsed["moodle_url"]), html=html)
        if intent == "status":
            return await self._cmd_status(parsed.get("run_ref"), html=html)
        if intent == "cancel":
            return await self._cmd_cancel(parsed.get("run_ref"), html=html)
        if intent == "results":
            return await self._cmd_results(parsed.get("run_ref"), html=html)
        if intent == "compare":
            return await self._cmd_compare(parsed.get("quiz_id"), html=html)
        if intent == "export":
            return await self._cmd_export(
                parsed.get("run_ref"), parsed.get("format", "json"), html=html
            )
        if intent == "sync_grades":
            return await self._cmd_sync_grades(parsed.get("run_ref"), html=html)
        if intent == "create":
            return await self._create_from_params(
                target_slug=parsed.get("target"),
                quiz_id=parsed.get("quiz_id"),
                mode=BenchmarkMode(parsed["mode"]),
                provider=AIProviderName(parsed["provider"]),
                model=str(parsed["model"]),
                q_timeout_ms=int(parsed["question_timeout_ms"]),
                exam_timeout_ms=int(parsed["exam_timeout_ms"]),
                multimodal_enabled=bool(parsed["multimodal_enabled"]),
                html=html,
            )
        return None

    async def handle_callback(
        self, data: str, *, html: bool = True
    ) -> tuple[str, TelegramReply | None]:
        """Handle inline keyboard callback data starting with ``bench:``."""
        parts = data.split(":")
        if len(parts) < 2 or parts[0] != "bench":
            return "Acción no reconocida", None
        action = parts[1]
        arg = parts[2] if len(parts) > 2 else ""

        if action == "menu":
            return "Menú", await self._menu(html=html)
        if action == "targets":
            return "Conexiones Moodle", await self._list_targets(html=html)
        if action == "sel" and arg:
            pending = self._pending_url_choice
            if pending is None:
                return "Selección expirada", TelegramReply(
                    text="No hay ningún enlace pendiente de selección. Envía el enlace de nuevo."
                )
            self._pending_url_choice = None
            reply = await self._create_from_url(
                moodle_url=str(pending["moodle_url"]),
                target_override=arg,
                mode=pending.get("mode"),
                provider=pending.get("provider"),
                model=pending.get("model"),
                q_timeout_ms=pending.get("q_timeout_ms"),
                exam_timeout_ms=pending.get("exam_timeout_ms"),
                multimodal_enabled=pending.get("multimodal_enabled"),
                html=html,
            )
            return f"Cuenta {arg}", reply
        if action == "new":
            return "Selecciona Moodle", await self._wizard_targets(html=html)
        if action == "t" and arg:
            self._draft.target = arg
            return f"Target: {arg}", self._wizard_mode(html=html)
        if action == "m" and arg in ("direct", "mcp", "browser"):
            self._draft.mode = BenchmarkMode(arg)
            return f"Modo: {arg}", self._wizard_provider(html=html)
        if action == "p" and arg in ("openai", "ollama", "opencode", "codex"):
            self._draft.provider = AIProviderName(arg)
            return f"Proveedor: {arg}", self._wizard_options(html=html)
        if action == "to" and arg.isdigit():
            self._draft.question_timeout_ms = int(arg) * 1000
            return f"Timeout: {arg}s", self._wizard_options(html=html)
        if action == "mm" and arg in ("on", "off"):
            self._draft.multimodal_enabled = arg == "on"
            return f"Multimodal: {arg}", self._wizard_options(html=html)
        if action == "go":
            quiz = self._draft.quiz_id or "1"
            reply = await self._create_from_params(
                target_slug=self._draft.target,
                quiz_id=quiz,
                mode=self._draft.mode,
                provider=self._draft.provider,
                model=self._draft.model,
                q_timeout_ms=self._draft.question_timeout_ms,
                exam_timeout_ms=self._draft.exam_timeout_ms,
                multimodal_enabled=self._draft.multimodal_enabled,
                html=html,
            )
            return "Benchmark encolado", reply
        if action == "st":
            return "Estado actualizado", await self._cmd_status(arg or None, html=html)
        if action == "cx":
            return "Cancelando...", await self._cmd_cancel(arg or None, html=html)
        if action == "res":
            return "Resultados", await self._cmd_results(arg or None, html=html)
        if action == "cmp":
            return "Comparativa", await self._cmd_compare(None, html=html)
        if action == "expj":
            return "Exportando JSON", await self._cmd_export(arg or None, "json", html=html)
        if action == "expc":
            return "Exportando CSV", await self._cmd_export(arg or None, "csv", html=html)
        if action == "sync":
            return "Sincronizando notas", await self._cmd_sync_grades(arg or None, html=html)
        return "Acción no reconocida", None

    async def _menu(self, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        cmd_create = fmt.code(
            "/bench crear <url | target quiz_id> [direct|mcp|browser] [proveedor] [modelo]"
        )
        cmd_defaults = fmt.code("/bench defaults [modo proveedor modelo timeout_s]")
        cmd_results = fmt.code("/bench resultados <id>")
        cmd_compare = fmt.code("/bench comparar [quiz_id]")
        cmd_export = fmt.code("/bench exportar <id> json|csv")
        cmd_grade = fmt.code("/bench calificar <id>")
        text = "\n\n".join(
            [
                f"🧪 {fmt.b('Moodle AI Benchmark Engine')}\n"
                "Controla benchmarks desde Telegram. Toda ejecución corre en el Worker local.",
                f"{fmt.b('Comandos')}\n"
                f"• {cmd_create}\n"
                f"• {cmd_defaults}\n"
                f"• {fmt.code('/bench estado [id]')} · {fmt.code('/bench cancelar <id>')}\n"
                f"• {cmd_results} · {cmd_compare}\n"
                f"• {cmd_export} · {cmd_grade}",
                fmt.i(
                    "También puedes pegar un enlace Moodle (solo o con instrucciones), "
                    "ej.: «https://moodle-lab.edu/mod/quiz/view.php?id=42 openai gpt-4o mcp 10s»."
                ),
            ]
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "+ Nuevo benchmark", "callback_data": "bench:new"},
                    {"text": "📋 Estado", "callback_data": "bench:st:"},
                ],
                [
                    {"text": "📊 Comparar modelos", "callback_data": "bench:cmp"},
                ],
            ]
        }
        return TelegramReply(text=text, reply_markup=kb)

    async def _list_targets(self, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        targets = await self.api.list_targets()
        if not targets:
            return TelegramReply(
                text=(
                    "No hay instancias Moodle autorizadas registradas. "
                    f"Usa {fmt.code('ponki benchmark targets add')}."
                )
            )
        lines = [f"🎯 {fmt.b('Conexiones Moodle autorizadas')}"]
        for t in targets:
            state = "✅" if t.enabled else "⛔"
            star = " ⭐" if t.is_default else ""
            acct = f" ({fmt.esc(t.account_label)})" if t.account_label else ""
            lines.append(
                f"• {state} {fmt.code(t.slug)}{star}{acct} — "
                f"{fmt.b(t.connection_status.value)} · {fmt.code(t.auth_mode.value)}\n"
                f"  {fmt.esc(t.base_url)}"
            )
        return TelegramReply(text="\n".join(lines))

    async def _wizard_targets(self, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        targets = [t for t in await self.api.list_targets() if t.enabled]
        if not targets:
            return TelegramReply(
                text=(
                    "No hay targets Moodle autorizados activos. "
                    f"Registra uno con {fmt.code('ponki benchmark targets add')}."
                )
            )
        rows = [
            [{"text": f"🎯 {t.slug} ({t.label[:24]})", "callback_data": f"bench:t:{t.slug}"}]
            for t in targets[:8]
        ]
        return TelegramReply(
            text=f"1/4 {fmt.b('Selecciona la instancia Moodle autorizada')}:",
            reply_markup={"inline_keyboard": rows},
        )

    def _wizard_mode(self, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        return TelegramReply(
            text=(
                f"2/4 Target {fmt.code(self._draft.target or '—')}. "
                f"{fmt.b('Selecciona la modalidad')}:"
            ),
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "⚡ Direct", "callback_data": "bench:m:direct"},
                        {"text": "🔌 MCP", "callback_data": "bench:m:mcp"},
                        {"text": "🌐 Browser", "callback_data": "bench:m:browser"},
                    ]
                ]
            },
        )

    def _wizard_provider(self, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        return TelegramReply(
            text=(
                f"3/4 Modo {fmt.b(self._draft.mode.value)}. {fmt.b('Selecciona proveedor de IA')}:"
            ),
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "OpenAI", "callback_data": "bench:p:openai"},
                        {"text": "Ollama", "callback_data": "bench:p:ollama"},
                    ],
                    [
                        {"text": "OpenCode", "callback_data": "bench:p:opencode"},
                        {"text": "Codex", "callback_data": "bench:p:codex"},
                    ],
                ]
            },
        )

    def _wizard_options(self, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        d = self._draft
        mm_str = "activado (nativo)" if d.multimodal_enabled else "desactivado"
        text = (
            f"4/4 {fmt.b('Configura opciones y confirma')}\n"
            f"• Target: {fmt.code(d.target or '—')} · Quiz: {fmt.code(d.quiz_id or '1')}\n"
            f"• Modo: {fmt.b(d.mode.value)} · "
            f"Proveedor: {fmt.code(d.provider.value)} / {fmt.code(d.model)}\n"
            f"• Timeout pregunta: {fmt.b(f'{d.question_timeout_ms // 1000}s')} · "
            f"Examen: {fmt.b(f'{d.exam_timeout_ms // 1000}s')}\n"
            f"• Multimodal: {fmt.b(mm_str)}"
        )
        return TelegramReply(
            text=text,
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "⏱ 5s", "callback_data": "bench:to:5"},
                        {"text": "⏱ 15s", "callback_data": "bench:to:15"},
                        {"text": "⏱ 30s", "callback_data": "bench:to:30"},
                        {"text": "⏱ 60s", "callback_data": "bench:to:60"},
                    ],
                    [
                        {"text": "🖼 Multimodal ON", "callback_data": "bench:mm:on"},
                        {"text": "📝 Solo texto", "callback_data": "bench:mm:off"},
                    ],
                    [{"text": "🚀 Iniciar benchmark", "callback_data": "bench:go"}],
                ]
            },
        )

    async def _cmd_create(self, args: list[str], *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        if args and extract_moodle_urls(args[0]):
            opts = _extract_nl_options(" ".join(args[1:]))
            return await self._create_from_url(
                moodle_url=args[0],
                mode=BenchmarkMode(opts["mode"]) if opts["mode"] else None,
                provider=AIProviderName(opts["provider"]) if opts["provider"] else None,
                model=opts["model"],
                q_timeout_ms=opts["question_timeout_ms"],
                exam_timeout_ms=opts["exam_timeout_ms"],
                multimodal_enabled=opts["multimodal_enabled"],
                html=html,
            )
        if len(args) < 2:
            usage = fmt.code(
                "/bench crear <url | target quiz_id> [direct|mcp|browser] "
                "[proveedor] [modelo] [q_timeout_s] [exam_timeout_s]"
            )
            return TelegramReply(text=f"Uso: {usage}")
        target_slug = args[0].lower()
        quiz_id = args[1]
        mode = BenchmarkMode(args[2].lower()) if len(args) > 2 else BenchmarkMode.DIRECT
        provider = AIProviderName(args[3].lower()) if len(args) > 3 else AIProviderName.OPENAI
        model = args[4] if len(args) > 4 else "gpt-4o-mini"
        q_timeout_ms = int(args[5]) * 1000 if len(args) > 5 and args[5].isdigit() else 15_000
        exam_timeout_ms = int(args[6]) * 1000 if len(args) > 6 and args[6].isdigit() else 600_000
        mm_enabled = not (len(args) > 7 and args[7].lower() in ("off", "false", "0", "no"))
        return await self._create_from_params(
            target_slug=target_slug,
            quiz_id=quiz_id,
            mode=mode,
            provider=provider,
            model=model,
            q_timeout_ms=q_timeout_ms,
            exam_timeout_ms=exam_timeout_ms,
            multimodal_enabled=mm_enabled,
            html=html,
        )

    async def _load_defaults(self) -> BenchmarkUserDefaults:
        if self.api.get_defaults is not None:
            return await self.api.get_defaults()
        return BenchmarkUserDefaults()

    async def _cmd_defaults(self, args: list[str], *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        defaults = await self._load_defaults()
        if not args or args[0].lower() in ("show", "ver", "mostrar"):
            mm = "ON" if defaults.multimodal.enabled else "OFF"
            return TelegramReply(
                text=(
                    f"⚙️ {fmt.b('Configuración predeterminada de benchmarks')}\n"
                    f"• Modo: {fmt.b(defaults.mode.value)} · "
                    f"Motor: {fmt.code(defaults.engine.value)}\n"
                    f"• Proveedor: {fmt.code(defaults.provider.value)} / "
                    f"{fmt.code(defaults.model)}\n"
                    f"• Timeout pregunta: "
                    f"{fmt.b(f'{defaults.execution.question_timeout_ms // 1000}s')} · "
                    f"Examen: {fmt.b(f'{defaults.execution.exam_timeout_ms // 1000}s')} · "
                    f"Multimodal: {fmt.b(mm)}\n"
                    + fmt.i(
                        "Actualiza con: /bench defaults <modo> <proveedor> <modelo> [timeout_s]"
                    )
                )
            )
        if self.api.update_defaults is None:
            return TelegramReply(
                text="Actualización de predeterminados no configurada en este puente."
            )
        try:
            mode = BenchmarkMode(args[0].lower()) if len(args) > 0 else defaults.mode
            provider = AIProviderName(args[1].lower()) if len(args) > 1 else defaults.provider
            model = args[2] if len(args) > 2 else defaults.model
            q_ms = (
                int(args[3]) * 1000
                if len(args) > 3 and args[3].isdigit()
                else defaults.execution.question_timeout_ms
            )
            updated = await self.api.update_defaults(
                BenchmarkUserDefaultsUpdateRequest(
                    default_target=defaults.default_target,
                    mode=mode,
                    engine=defaults.engine,
                    provider=provider,
                    model=model,
                    execution=defaults.execution.model_copy(update={"question_timeout_ms": q_ms}),
                    multimodal=defaults.multimodal,
                    metrics=defaults.metrics,
                )
            )
        except ValueError as exc:
            return TelegramReply(text=f"⚠️ Parámetros inválidos: {fmt.esc(exc)}")
        return TelegramReply(
            text=(
                f"✅ {fmt.b('Predeterminados actualizados')}: "
                f"{fmt.b(updated.mode.value)} · {fmt.code(updated.provider.value)} / "
                f"{fmt.code(updated.model)} · "
                f"{fmt.b(f'{updated.execution.question_timeout_ms // 1000}s')}"
            )
        )

    async def _create_from_url(
        self,
        *,
        moodle_url: str,
        mode: BenchmarkMode | None,
        provider: AIProviderName | None,
        model: str | None,
        q_timeout_ms: int | None,
        exam_timeout_ms: int | None,
        multimodal_enabled: bool | None,
        html: bool,
        target_override: str | None = None,
    ) -> TelegramReply:
        fmt = Fmt(html=html)
        try:
            parsed = parse_moodle_quiz_url(moodle_url)
        except MoodleUrlError as exc:
            return TelegramReply(text=f"⚠️ Enlace Moodle inválido o bloqueado: {fmt.esc(exc)}")

        # If link points to review.php, handle deferred grade sync without re-running the quiz!
        if parsed.page_kind is MoodleQuizPageKind.REVIEW:
            return await self._sync_grades_from_url(parsed.normalized_url, html=html)

        defaults = await self._load_defaults()
        targets = await self.api.list_targets()
        selected, enabled_candidates, disabled_candidates = select_target_for_url(
            parsed, targets, preferred_slug=target_override or defaults.default_target
        )
        if selected is None and len(enabled_candidates) > 1:
            self._pending_url_choice = {
                "moodle_url": parsed.normalized_url,
                "mode": mode,
                "provider": provider,
                "model": model,
                "q_timeout_ms": q_timeout_ms,
                "exam_timeout_ms": exam_timeout_ms,
                "multimodal_enabled": multimodal_enabled,
            }
            rows = [
                [
                    {
                        "text": (
                            f"👤 {t.slug}"
                            + (f" ({t.account_label})" if t.account_label else "")
                            + f" [{t.connection_status.value}]"
                        ),
                        "callback_data": f"bench:sel:{t.slug}",
                    }
                ]
                for t in enabled_candidates[:8]
            ]
            return TelegramReply(
                text=(
                    f"👥 Hay {fmt.b(len(enabled_candidates))} cuentas Moodle registradas para "
                    f"{fmt.code(parsed.host)}.\n"
                    "Selecciona con cuál conexión deseas ejecutar este enlace:"
                ),
                reply_markup={"inline_keyboard": rows},
            )
        if selected is None:
            if disabled_candidates:
                disabled_match = disabled_candidates[0]
                return TelegramReply(
                    text=(
                        f"⚠️ La instancia Moodle {fmt.code(disabled_match.slug)} "
                        f"({fmt.code(parsed.host)}) está deshabilitada. "
                        "Habilítala antes de ejecutar."
                    )
                )
            return TelegramReply(
                text=(
                    f"🔒 El dominio {fmt.code(parsed.host)} no está registrado como "
                    "conexión Moodle autorizada.\n"
                    f"Configúralo primero con {fmt.code('ponki benchmark targets add')} "
                    "o desde el dashboard antes de lanzar el benchmark."
                )
            )
        enabled_match = selected
        eff_mode = mode or defaults.mode
        eff_provider = provider or defaults.provider
        eff_model = model or defaults.model
        eff_q_ms = q_timeout_ms or defaults.execution.question_timeout_ms
        eff_e_ms = exam_timeout_ms or defaults.execution.exam_timeout_ms
        eff_mm = defaults.multimodal.enabled if multimodal_enabled is None else multimodal_enabled

        req = BenchmarkCreateRequest(
            moodle_url=parsed.normalized_url,
            target=enabled_match.slug,
            quiz_id=parsed.quiz_id,
            moodle_attempt_id=parsed.attempt_id,
            mode=eff_mode,
            engine=defaults.engine,
            provider=eff_provider,
            model=eff_model,
            execution=defaults.execution.model_copy(
                update={"question_timeout_ms": eff_q_ms, "exam_timeout_ms": eff_e_ms}
            ),
            multimodal=defaults.multimodal.model_copy(
                update={
                    "enabled": eff_mm,
                    "mode": MultimodalMode.NATIVE if eff_mm else MultimodalMode.DISABLED,
                }
            ),
            metrics=defaults.metrics,
        )
        run = await self.api.create_benchmark(req)
        short = self._remember_run(run)
        if self.api.poke_worker is not None:
            self.api.poke_worker()
        action_note = (
            f"Reanudando intento {fmt.code(parsed.attempt_id)}"
            if parsed.attempt_id
            else "Iniciando o retomando intento autorizado"
        )
        text = (
            f"🚀 {fmt.b('Benchmark encolado desde enlace')} {fmt.code(short)}\n"
            f"• Target: {fmt.code(run.target_slug)} · Quiz: {fmt.code(run.quiz_id)}\n"
            f"• {action_note}\n"
            f"• Modo: {fmt.b(run.mode.value)} · {fmt.code(run.provider)} / {fmt.code(run.model)}\n"
            f"• Ejecución: {fmt.b(run.execution_status.value)} · "
            f"Evaluación: {fmt.b(run.evaluation_status.value)}\n"
            + fmt.i("El Worker local reutilizará tu sesión autenticada y te avisará al terminar.")
        )
        return TelegramReply(
            text=text,
            reply_markup=run_inline_keyboard(str(run.id), include_cancel=True, include_sync=False),
        )

    async def _sync_grades_from_url(self, moodle_url: str, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        try:
            parsed = parse_moodle_quiz_url(moodle_url)
        except MoodleUrlError as exc:
            return TelegramReply(text=f"⚠️ Enlace Moodle inválido: {fmt.esc(exc)}")

        targets = await self.api.list_targets()
        defaults = await self._load_defaults()
        enabled_match, enabled_candidates, _ = select_target_for_url(
            parsed, targets, preferred_slug=defaults.default_target
        )
        if enabled_match is None and enabled_candidates:
            enabled_match = enabled_candidates[0]
        if enabled_match is None:
            return TelegramReply(
                text=(
                    f"🔒 El dominio {fmt.code(parsed.host)} no está registrado. "
                    "Configura primero la conexión Moodle autorizada."
                )
            )
        run_id: UUID | None = None
        if self.api.resolve_url is not None:
            resolved = await self.api.resolve_url(parsed.normalized_url)
            run_id = resolved.existing_run_id
        if run_id is None:
            runs = await self.api.list_benchmarks()
            for r in runs:
                if r.target_slug == enabled_match.slug and (
                    (parsed.quiz_id and r.quiz_id == parsed.quiz_id)
                    or (
                        parsed.attempt_id
                        and r.config.get("requested_attempt_id") == parsed.attempt_id
                    )
                ):
                    run_id = r.id
                    break
        if run_id is None:
            return TelegramReply(
                text=(
                    f"No encontré una ejecución previa para el enlace en "
                    f"{fmt.code(enabled_match.slug)}. Usa {fmt.code('/bench estado')} "
                    "para listar tus benchmarks."
                )
            )
        return await self._cmd_sync_grades(str(run_id), html=html)

    async def _create_from_params(
        self,
        *,
        target_slug: str | None,
        quiz_id: str | None,
        mode: BenchmarkMode,
        provider: AIProviderName,
        model: str,
        q_timeout_ms: int,
        exam_timeout_ms: int,
        multimodal_enabled: bool,
        html: bool,
    ) -> TelegramReply:
        fmt = Fmt(html=html)
        targets = [t for t in await self.api.list_targets() if t.enabled]
        chosen_target = target_slug or (targets[0].slug if len(targets) == 1 else None)
        if not chosen_target or not any(t.slug == chosen_target for t in targets):
            avail = ", ".join(t.slug for t in targets) or "ninguno"
            return TelegramReply(
                text=f"⚠️ Target Moodle no autorizado o faltante. Registrados: {fmt.code(avail)}."
            )
        if not quiz_id:
            return TelegramReply(
                text=f"⚠️ Indica el {fmt.code('quiz_id')} del cuestionario de laboratorio."
            )
        req = BenchmarkCreateRequest(
            target=chosen_target,
            quiz_id=quiz_id,
            mode=mode,
            engine=BenchmarkEngine.PERSISTENT_BROWSER,
            provider=provider,
            model=model,
            execution=BenchmarkExecutionConfig(
                question_timeout_ms=q_timeout_ms,
                exam_timeout_ms=exam_timeout_ms,
            ),
            multimodal=BenchmarkMultimodalConfig(
                enabled=multimodal_enabled,
                mode=MultimodalMode.NATIVE if multimodal_enabled else MultimodalMode.DISABLED,
            ),
        )
        run = await self.api.create_benchmark(req)
        short = self._remember_run(run)
        if self.api.poke_worker is not None:
            self.api.poke_worker()
        text = (
            f"🚀 {fmt.b('Benchmark encolado')} {fmt.code(short)}\n"
            f"• Target: {fmt.code(run.target_slug)} · Quiz: {fmt.code(run.quiz_id)}\n"
            f"• Modo: {fmt.b(run.mode.value)} · {fmt.code(run.provider)} / {fmt.code(run.model)}\n"
            f"• Ejecución: {fmt.b(run.execution_status.value)} · "
            f"Evaluación: {fmt.b(run.evaluation_status.value)}\n"
            f"{fmt.i('El Worker local tomará el trabajo y te avisará al terminar.')}"
        )
        return TelegramReply(
            text=text,
            reply_markup=run_inline_keyboard(str(run.id), include_cancel=True, include_sync=False),
        )

    async def _cmd_status(self, ref: str | None, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        if ref:
            rid = await self._resolve_run_id(ref)
            if rid is None:
                return TelegramReply(text=f"No encontré el benchmark {fmt.code(ref)}.")
            run = await self.api.get_benchmark(rid)
            short = self._remember_run(run)
            m = run.metrics
            acc = f"{m.accuracy * 100:.1f}%" if m.accuracy is not None else "pendiente"
            total_q = run.progress.total_questions or m.total_questions
            text = (
                f"📌 {fmt.b('Benchmark')} {fmt.code(short)}\n"
                f"• Target: {fmt.code(run.target_slug)} · Quiz: {fmt.code(run.quiz_id)}\n"
                f"• Modo: {fmt.b(run.mode.value)} · "
                f"{fmt.code(run.provider)} / {fmt.code(run.model)}\n"
                f"• Ejecución: {fmt.b(run.execution_status.value)} · "
                f"Evaluación: {fmt.b(run.evaluation_status.value)}\n"
                f"• Progreso: {fmt.b(f'{run.progress.answered}/{total_q}')} · "
                f"Precisión: {fmt.b(acc)}"
            )
            active = run.execution_status.value in ("pending", "running")
            return TelegramReply(
                text=text,
                reply_markup=run_inline_keyboard(
                    str(run.id),
                    include_cancel=active,
                    include_sync=run.evaluation_status is not EvaluationStatus.GRADED,
                ),
            )
        runs = await self.api.list_benchmarks()
        if not runs:
            return TelegramReply(text="Aún no hay benchmarks registrados.")
        lines = [f"📋 {fmt.b('Benchmarks recientes')}"]
        kb_rows: list[list[dict[str, str]]] = []
        for r in runs[:6]:
            short = self._remember_run(r)
            acc = f"{r.metrics.accuracy * 100:.0f}%" if r.metrics.accuracy is not None else "pend."
            lines.append(
                f"• {fmt.code(short)} · quiz {fmt.code(r.quiz_id)} · {fmt.esc(r.model)} "
                f"[{fmt.b(r.execution_status.value)} / {fmt.i(r.evaluation_status.value)}] · {acc}"
            )
            kb_rows.append(
                [
                    {"text": f"📌 {short}", "callback_data": f"bench:st:{short}"},
                    {"text": "📊 Ver", "callback_data": f"bench:res:{short}"},
                ]
            )
        return TelegramReply(text="\n".join(lines), reply_markup={"inline_keyboard": kb_rows})

    async def _cmd_cancel(self, ref: str | None, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        rid = await self._resolve_run_id(ref)
        if rid is None:
            return TelegramReply(text="Indica el ID del benchmark a cancelar.")
        run = await self.api.cancel_benchmark(rid, "Cancelado desde Telegram")
        short = self._remember_run(run)
        return TelegramReply(
            text=f"🛑 Benchmark {fmt.code(short)} marcado como {fmt.b(run.execution_status.value)}."
        )

    async def _cmd_results(self, ref: str | None, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        rid = await self._resolve_run_id(ref)
        if rid is None:
            return TelegramReply(text="No encontré el benchmark solicitado.")
        data = await self.api.get_results(rid)
        r = data.run
        m = r.metrics
        short = self._remember_run(r)
        acc = f"{m.accuracy * 100:.1f}%" if m.accuracy is not None else "pendiente"
        score = (
            f"{m.total_score:g}/{m.max_score:g}"
            if m.total_score is not None and m.max_score is not None
            else "pendiente"
        )
        t_acc = f"{m.textual.accuracy * 100:.1f}%" if m.textual.accuracy is not None else "—"
        v_acc = f"{m.visual.accuracy * 100:.1f}%" if m.visual.accuracy is not None else "—"
        p50 = f"{m.p50_ms:.0f} ms" if m.p50_ms is not None else "—"
        p95 = f"{m.p95_ms:.0f} ms" if m.p95_ms is not None else "—"
        text = (
            f"📊 {fmt.b('Resultados benchmark')} {fmt.code(short)}\n"
            f"• Target: {fmt.code(r.target_slug)} · Quiz: {fmt.code(r.quiz_id)} · "
            f"Modo: {fmt.b(r.mode.value)}\n"
            f"• Modelo: {fmt.code(r.provider)} / {fmt.code(r.model)}\n"
            f"• Ejecución: {fmt.b(r.execution_status.value)} · "
            f"Evaluación: {fmt.b(r.evaluation_status.value)}\n"
            f"• Preguntas: {fmt.b(f'{m.answered}/{m.total_questions}')} respondidas "
            f"(calificadas: {m.graded_questions}, pendientes: {m.pending_grading_questions})\n"
            f"• Precisión: {fmt.b(acc)} · Nota: {fmt.b(score)}\n"
            f"• Textuales: {fmt.b(t_acc)} ({m.textual.total}) · "
            f"Visuales: {fmt.b(v_acc)} ({m.visual.total})\n"
            f"• Latencia p50: {fmt.b(p50)} · p95: {fmt.b(p95)} · MCP calls: {m.mcp_calls}"
        )
        return TelegramReply(
            text=text,
            reply_markup=run_inline_keyboard(
                str(r.id),
                include_cancel=False,
                include_sync=r.evaluation_status is not EvaluationStatus.GRADED,
            ),
        )

    async def _cmd_compare(self, quiz_id: str | None, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        comp = await self.api.compare(quiz_id)
        if not comp.items:
            return TelegramReply(text="No hay benchmarks para comparar.")
        header = f"🏆 {fmt.b('Comparativa de modelos')}" + (
            f" (quiz {fmt.code(quiz_id)})" if quiz_id else ""
        )
        lines = [header]
        for row in comp.items[:10]:
            acc = f"{row.accuracy * 100:.1f}%" if row.accuracy is not None else "pend."
            p50 = f"{row.p50_ms:.0f}ms" if row.p50_ms is not None else "—"
            lines.append(
                f"• {fmt.code(str(row.run_id)[:8])} {fmt.b(row.model)} ({row.mode.value}) — "
                f"precisión {fmt.b(acc)} · p50 {p50} · [{row.evaluation_status.value}]"
            )
        return TelegramReply(text="\n".join(lines))

    async def _cmd_export(self, ref: str | None, export_fmt: str, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        rid = await self._resolve_run_id(ref)
        if rid is None:
            return TelegramReply(text="No encontré el benchmark para exportar.")
        data = await self.api.get_results(rid)
        short = self._remember_run(data.run)
        if export_fmt == "csv":
            raw = export_csv_bytes(data.results)
            return TelegramReply(
                text=f"📥 Exportación CSV lista para {fmt.code(short)}.",
                document=(f"benchmark_{short}.csv", raw, "text/csv", f"Benchmark {short} (CSV)"),
            )
        raw = export_json_bytes(data.run.model_dump(mode="json"), data.questions, data.results)
        return TelegramReply(
            text=f"📥 Exportación JSON lista para {fmt.code(short)}.",
            document=(
                f"benchmark_{short}.json",
                raw,
                "application/json",
                f"Benchmark {short} (JSON)",
            ),
        )

    async def _cmd_sync_grades(self, ref: str | None, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        rid = await self._resolve_run_id(ref)
        if rid is None:
            return TelegramReply(text="Indica el ID del benchmark para sincronizar calificaciones.")
        resp = await self.api.sync_grades(rid)
        if self.api.poke_worker is not None:
            self.api.poke_worker()
        return TelegramReply(
            text=(
                f"🎓 {fmt.b('Sincronización diferida de notas encolada')}\n"
                f"• Benchmark: {fmt.code(str(resp.run_id)[:8])} · "
                f"Trabajo: {fmt.code(str(resp.job_id)[:8])}\n"
                f"{fmt.i('No vuelve a ejecutar el examen ni consume tokens de IA.')}"
            )
        )
