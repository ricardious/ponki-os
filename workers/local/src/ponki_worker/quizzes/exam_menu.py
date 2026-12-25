"""Owner-only, live Moodle listings. Discovery never opens an attempt."""

import asyncio
import json
import sqlite3
from datetime import timedelta
from secrets import token_hex
from typing import Any

from ponki_worker.academic.autosubmit import course_allowed
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import SnapshotStore, plain
from ponki_worker.agents.base import AgentPaths
from ponki_worker.errors import PonkiError
from ponki_worker.integrations.moodle.session import LocalQuizDefaultsStore, MoodleTargetStore
from ponki_worker.quizzes.autoquiz import (
    AutoQuizRecord,
    AutoQuizTelegramController,
    _unix_to_dt,
    _when_local,
    exam_budget,
    execute_scheduled_quiz,
    fetch_live_quizzes,
    format_quiz_result_message,
    inspect_live_quiz,
    resolve_quiz_target,
)
from ponki_worker.quizzes.local_ai import resolve_exam_ai
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.quizzes.telegram_control import TelegramReply
from ponki_worker.quizzes.timing import duration, start_time, warning
from ponki_worker.telegram import Fmt, TelegramSender


def button(text: str, command: str) -> dict[str, str]:
    return {"text": text, "callback_data": f"exam:{command}"}


class ExamMenu:
    def __init__(self, controller: AutoQuizTelegramController, snapshots: SnapshotStore) -> None:
        self.ctrl = controller
        self.snapshots = snapshots
        self.pending: dict[str, Any] = {}
        self.path = controller.quiz_store.path.with_name("reminders.json")

    def reminders(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text())

    async def announce(self, sender: TelegramSender) -> None:
        if not self.path.exists():
            return
        try:
            reminders = self.reminders()
            now = self.ctrl.now().timestamp()
            for key, reminder in list(reminders.items()):
                if now >= reminder["at"]:
                    if now < reminder["close"]:
                        await sender.send(
                            f"⏰ {reminder['name']} · Revisa /iniciarquiz {key} o /examenes."
                        )
                    del reminders[key]
                    write_private(self.path, json.dumps(reminders))
        except (ValueError, OSError, KeyError, TypeError):
            return

    def retry_blocked(self, item: AutoQuizRecord) -> bool:
        if item.questions_answered or item.questions_total:
            return True
        if not item.run_id:
            return False
        local = LocalQuizStore(self.ctrl.quiz_store.path.parent.parent)
        run = local.load_run(item.run_id)
        return bool(
            not run
            or (
                run["moodle_attempt_id"]
                or run["execution_status"] != "failed"
                or local.load_results(item.run_id)
            )
        )

    async def screen(self, command: str, *, html: bool = True) -> TelegramReply:
        fmt = Fmt(html=html)
        try:
            if not self.ctrl.client_factory:
                return TelegramReply("Configura la sesión de UEDi.")
            snapshot = self.snapshots.load()
            if not snapshot:
                return TelegramReply("Primero ejecuta ponki academic sync.")
            parts = command.split()
            if not parts:
                return TelegramReply("Usa /examenes.")
            action = parts[0].split("@")[0].lower().lstrip("/")
            if action not in {"examenes", "iniciarquiz", "recordarquiz", "limpiarquiz"}:
                return TelegramReply("Usa /examenes.")
            async with self.ctrl.client_factory() as (client, uid, site):
                live = await fetch_live_quizzes(client, snapshot)
                now = self.ctrl.now()
                cfg = self.ctrl.config_store.load()
                state = self.ctrl.quiz_store.load()
                rows = []
                lines = []
                listing = action == "examenes"
                key = parts[1] if len(parts) > 1 else ""
                if action in {"iniciarquiz", "limpiarquiz"} and (
                    previous := self.ctrl.quiz_store.find_by_code(state, key)
                ):
                    key = str(previous.cmid)
                if listing:
                    lines.append(fmt.b("Exámenes · UEDi"))
                for course, raw in sorted(live, key=lambda p: p[1].get("timeclose") or 2**50):
                    cmid = raw.get("coursemodule")
                    if not isinstance(cmid, int) or cmid <= 0 or (not listing and str(cmid) != key):
                        continue
                    opened = _unix_to_dt(raw.get("timeopen"))
                    close = _unix_to_dt(raw.get("timeclose"))
                    if close and now >= close:
                        if not listing:
                            return TelegramReply("El cuestionario ya cerró en UEDi.")
                        continue
                    name = plain(raw.get("name"))[:100] or f"Examen {cmid}"
                    seconds = int(raw.get("timelimit") or 0)
                    start = (
                        start_time(opened, close, seconds, cfg.quiz_fallback_minutes)
                        if close
                        else None
                    )
                    status = (
                        f"Abre {_when_local(opened)}" if opened and opened > now else "En horario"
                    )
                    item = state.quizzes.get(str(cmid))
                    retry = bool(item and item.status in ("rejected", "failed"))
                    if item:
                        status += {
                            "rejected": " · Rechazo anterior",
                            "held": " · Falta tu parte",
                            "failed": " · Fallo anterior",
                        }.get(item.status, f" · {item.status}")
                    detail = (
                        f"{fmt.b(name)} · {fmt.code(cmid)}\n"
                        f"{fmt.esc(course.name[:65])} · {status}\n"
                        f"Duración {duration(seconds)}"
                    )
                    if close and start:
                        detail += (
                            f" · Cierre {_when_local(close)}\n"
                            f"Inicio recomendado {_when_local(start)}"
                        )
                        if note := warning(now, opened, close, seconds):
                            detail += "\n" + note
                    else:
                        detail += " · Sin cierre indicado"
                    if listing:
                        lines.append(detail)
                        label = "Revisar" if retry else "Ver"
                        rows.append(
                            [button(f"{label} {cmid} · {name[:28]}", f"iniciarquiz {cmid}")]
                        )
                        continue
                    if site.startswith("https://"):
                        rows.append(
                            [
                                {
                                    "text": "Abrir en UEDi",
                                    "url": site.rstrip("/") + f"/mod/quiz/view.php?id={cmid}",
                                }
                            ]
                        )
                    if action == "recordarquiz":
                        if not start or not close or start <= now:
                            return TelegramReply("Ya pasó el inicio recomendado o falta el cierre.")
                        reminders = self.reminders()
                        at = max(opened or now, start - timedelta(minutes=5), now)
                        reminders[key] = {
                            "name": name,
                            "at": at.timestamp(),
                            "close": close.timestamp(),
                        }
                        write_private(self.path, json.dumps(reminders))
                        return TelegramReply(
                            f"Recordatorio para {_when_local(at)}. No abre un intento."
                        )
                    if start and start > now:
                        rows.append([button("Recordarme", f"recordarquiz {cmid}")])
                    target = resolve_quiz_target(
                        MoodleTargetStore(self.ctrl.config_dir), cfg, site_url=site, user_id=uid
                    )
                    info = await inspect_live_quiz(client, uid, course, raw, target=target, now=now)
                    if action == "limpiarquiz":
                        if info.has_owner_attempt:
                            return TelegramReply(
                                "Ya existe un intento iniciado o terminado en UEDi; "
                                "no se puede limpiar el registro local."
                            )
                        if item is None:
                            return await self.screen(f"iniciarquiz {cmid}", html=html)
                        if item.questions_answered or item.questions_total:
                            return TelegramReply(
                                "El registro local tiene preguntas respondidas y no se puede "
                                "limpiar."
                            )
                        with self.ctrl.quiz_store.exclusive():
                            fresh = self.ctrl.quiz_store.load()
                            fresh.quizzes.pop(str(cmid), None)
                            self.ctrl.quiz_store.save(fresh)
                        return await self.screen(f"iniciarquiz {cmid}", html=html)
                    if not course_allowed(cfg, course):
                        info.problems.append("curso excluido en la configuración")
                    can_clear_local = False
                    if retry and item:
                        if (
                            item.course_id != course.id
                            or item.quiz_instance_id != info.quiz_instance_id
                        ):
                            info.problems.append(
                                "la actividad no coincide con el registro anterior"
                            )
                        elif self.retry_blocked(item):
                            info.problems.append(
                                "no se pudo descartar un intento previo en la PC. Revisa UEDi"
                            )
                            if (
                                not info.has_owner_attempt
                                and not item.questions_answered
                                and not item.questions_total
                            ):
                                can_clear_local = True
                        if item.status == "rejected" and item.detail:
                            detail += "\nRechazo anterior: " + fmt.esc(item.detail[:300])
                        elif item.status == "failed":
                            detail += "\nLa ejecución anterior falló."
                    elif item and item.status not in ("scheduled", "cancelled"):
                        info.problems.append("ya existe una ejecución o intento registrado")
                        if (
                            not info.has_owner_attempt
                            and not item.questions_answered
                            and not item.questions_total
                        ):
                            can_clear_local = True
                    if info.problems or not close or not start or not target:
                        detail += "\nImpedimento actual: " + fmt.esc("; ".join(info.problems))
                        if can_clear_local:
                            detail += "\n" + fmt.code(f"/limpiarquiz {cmid}")
                            rows.append(
                                [button("Limpiar registro local (0/0)", f"limpiarquiz {cmid}")]
                            )
                        if retry:
                            rows.append([button("Volver a comprobar", f"iniciarquiz {cmid}")])
                    else:
                        defaults = LocalQuizDefaultsStore(self.ctrl.config_dir).load()
                        execution = defaults.execution
                        ai = resolve_exam_ai(
                            AgentPaths(
                                self.ctrl.config_dir, self.ctrl.quiz_store.path.parent.parent
                            ),
                            defaults,
                        )
                        detail += "\nIA: " + fmt.esc(ai.label)
                        if info.warnings:
                            detail += "\n⚠️ Léelo en UEDi antes: " + fmt.esc(
                                "; ".join(info.warnings)
                            )
                        if "exam_timeout_ms" in execution.model_fields_set:
                            detail += "\nTope local: " + duration(execution.exam_timeout_ms // 1000)
                        if retry:
                            reason = ""
                            if not exam_budget(defaults, close, seconds, self.ctrl.now()):
                                reason = "Tiempo insuficiente para abrir un intento seguro."
                            elif ai.override and await asyncio.to_thread(
                                ai.override.adapter.problem
                            ):
                                reason = f"{ai.provider.value} no está listo. Revisa /provider."
                            if reason:
                                rows.append([button("Volver a comprobar", f"iniciarquiz {cmid}")])
                                return TelegramReply(
                                    detail + "\nImpedimento actual: " + fmt.esc(reason),
                                    {"inline_keyboard": rows},
                                )
                        binding = (
                            ai.label,
                            site,
                            uid,
                            target.slug,
                            course.id,
                            info.quiz_instance_id,
                            cmid,
                            name,
                            opened,
                            close,
                            seconds,
                            item.model_dump_json() if item else None,
                        )
                        if len(parts) == 4 and parts[2] == "confirmar":
                            pending = self.pending.pop(parts[3], None)
                            if (
                                not pending
                                or pending[0] != binding
                                or pending[1] <= self.ctrl.now()
                            ):
                                return TelegramReply(
                                    "Confirmación vencida o datos cambiados. Vuelve a /examenes."
                                )
                            with self.ctrl.quiz_store.exclusive():
                                state = self.ctrl.quiz_store.load()
                                if state.quizzes.get(key) != item:
                                    return TelegramReply("El estado cambió. Revisa /examenes.")
                                rec = AutoQuizRecord(
                                    cmid=cmid,
                                    quiz_instance_id=info.quiz_instance_id,
                                    course_id=course.id,
                                    course=course.name,
                                    name=name,
                                    code=item.code if retry and item else token_hex(4),
                                    trigger_reason="manual",
                                    timeopen=opened,
                                    timeclose=close,
                                    timelimit_seconds=seconds,
                                    fallback_at=start,
                                    submits_itself=info.submits_itself,
                                    created_at=now,
                                    updated_at=now,
                                )
                                done = await execute_scheduled_quiz(
                                    client=client,
                                    user_id=uid,
                                    config_dir=self.ctrl.config_dir,
                                    quiz_store=self.ctrl.quiz_store,
                                    config=cfg,
                                    record=rec,
                                    mode="manual",
                                    expected_ai=ai.label,
                                    run_quiz=self.ctrl.run_quiz,
                                    site_url=site,
                                    now=self.ctrl.now(),
                                )
                                state.quizzes[key] = done
                                self.ctrl.quiz_store.save(state)
                                return TelegramReply(
                                    format_quiz_result_message(done, mode="manual", html=html)
                                )
                        token = token_hex(6)
                        self.pending = {token: (binding, now + timedelta(minutes=2))}
                        confirm = f"iniciarquiz {cmid} confirmar {token}"
                        detail += (
                            "\nConfirmar consume un intento y cuota de IA. "
                            "Puede enviar respuestas a UEDi.\n" + fmt.code("/" + confirm)
                        )
                        rows.append(
                            [
                                button(
                                    "Confirmar reintento" if retry else "Confirmar inicio ahora",
                                    confirm,
                                )
                            ]
                        )
                    if item and item.status == "scheduled":
                        detail += "\n" + fmt.code(f"/cancelarquiz {item.code}")
                        rows.append([button("Cancelar respaldo", f"cancelarquiz {item.code}")])
                    return TelegramReply(detail, {"inline_keyboard": rows} if rows else None)
                if not rows:
                    return TelegramReply("No encontré cuestionarios vigentes. Revisa /examenes.")
                page = int(key) if key.isdecimal() and len(key) < 6 else 0
                offset = min(page, (len(rows) - 1) // 6) * 6
                nav = []
                if offset:
                    nav.append(button("Anterior", f"examenes {offset // 6 - 1}"))
                if offset + 6 < len(rows):
                    nav.append(button("Siguiente", f"examenes {offset // 6 + 1}"))
                return TelegramReply(
                    "\n\n".join(
                        [
                            lines[0],
                            *lines[offset + 1 : offset + 7],
                            "Usa /iniciarquiz ID para ver requisitos.",
                        ]
                    ),
                    {"inline_keyboard": rows[offset : offset + 6] + ([nav] if nav else [])},
                )
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
            return TelegramReply("No pude leer los datos del cuestionario. Revisa /examenes.")
        except PonkiError as exc:
            return TelegramReply("No pude comprobar UEDi. " + fmt.esc(exc))
