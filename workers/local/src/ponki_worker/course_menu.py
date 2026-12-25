"""Private Telegram navigation. Only fixed read-only shortcuts can dispatch commands."""

from ponki_worker.academic.sync import SnapshotStore
from ponki_worker.quizzes.telegram_control import TelegramReply
from ponki_worker.telegram import Fmt

SHORTCUTS = {
    "tareas": "📋 Tareas",
    "plan": "📅 Plan semanal",
    "repaso": "🧠 Repasar",
    "dominio": "🎯 Dominio",
    "clases": "🎙 Clases",
    "borradores": "📄 Borradores",
    "procesos": "⏳ Procesos",
    "cursos": "📚 Cursos",
    "examenes": "📝 Exámenes",
    "resumen": "Resumen",
    "entrar": "🔐 Dashboard",
    "ayuda": "Ayuda",
}
COURSE_COMMANDS = {"cursos", "archivados", "archivar", "restaurar"}
PAGE = 8


def button(label: str, action: str) -> dict[str, str]:
    return {"text": label, "callback_data": "nav:" + action}


def home(text: str = "¿Qué quieres consultar?") -> TelegramReply:
    buttons = [button(label, cmd) for cmd, label in SHORTCUTS.items()]
    return TelegramReply(
        text, {"inline_keyboard": [buttons[i : i + 2] for i in range(0, len(buttons), 2)]}
    )


def courses(
    store: SnapshotStore, command: str, arg: str, fmt: Fmt, *, page: int = 0
) -> tuple[TelegramReply, bool]:
    full = store.load_all()
    if not full:
        return TelegramReply("Primero ejecuta ponki academic sync en la PC."), False
    prefs = store.visibility()
    if command in {"archivar", "restaurar"}:
        show = command == "restaurar"
        course = next((c for c in full.courses if str(c.id) == arg), None)
        if not course:
            return TelegramReply(
                f"Usa /{command} ID o elige el curso en /{'archivados' if show else 'cursos'}."
            ), False
        name = fmt.b(" ".join(course.name.split())[:140])
        if prefs.visible(course, full.taken_at) == show:
            return TelegramReply(
                f"{name} ya está {'activo' if show else 'archivado'}. Usa /menu."
            ), False
        store.set_visible(course, show)
        message = (
            f"Restauré {name}. La próxima sincronización actualizará sus datos."
            if show
            else f"Archivé {name}. Los datos y las entregas programadas se conservan. "
            "Limpié el contexto reciente del chat."
        )
        undo = button(
            "Archivar" if show else "Restaurar",
            f"{'archivar' if show else 'restaurar'}:{course.id}",
        )
        return TelegramReply(
            message,
            {"inline_keyboard": [[undo, button("Cursos", "cursos")], [button("Menú", "menu")]]},
        ), not show

    archived = command == "archivados"
    items = [c for c in full.courses if prefs.visible(c, full.taken_at) != archived]
    page = min(page, max(0, (len(items) - 1) // PAGE))
    action = "Restaurar" if archived else "Archivar"
    title = "Cursos archivados" if archived else "Cursos activos"
    lines = [fmt.b(f"{title} · {len(items)}")]
    rows = []
    if items:
        lines.append(
            "Toca un botón para restaurar el curso."
            if archived
            else "Archivar oculta el curso y limpia el contexto del chat. "
            "Se conservan los archivos y las entregas programadas."
        )
    for c in items[page * PAGE : (page + 1) * PAGE]:
        name = " ".join(c.name.split())
        lines.append(f"{fmt.code(str(c.id))} · {fmt.esc(name[:140])}")
        rows.append([button(f"{action} · {c.id} · {name[:32]}", f"{action.lower()}:{c.id}")])
    nav = []
    if page:
        nav.append(button("← Anterior", f"{command}:{page - 1}"))
    if (page + 1) * PAGE < len(items):
        nav.append(button("Siguiente →", f"{command}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            button("Activos", "cursos") if archived else button("Archivados", "archivados"),
            button("Menú", "menu"),
        ]
    )
    return TelegramReply("\n".join(lines), {"inline_keyboard": rows}), False
