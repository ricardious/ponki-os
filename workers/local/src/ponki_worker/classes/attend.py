"""Enter a scheduled class through the owner's browser and tell them how it goes (ADR-0034)."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from ponki_worker.classes.live import Receiver
from ponki_worker.classes.schedule import GRACE, ScheduleStore, Slot, skip_button
from ponki_worker.telegram import Fmt

HEAD_START = timedelta(minutes=1)
PATIENCE = timedelta(minutes=8)
TROUBLE = {
    "": "La extensión de Meet no respondió. Comprueba que el navegador esté abierto y que la "
    "extensión esté actualizada y con su token.",
    "lobby": "La página de Meet no mostró el botón para entrar.",
    "blocked": "El navegador no confirmó el bloqueo de micrófono y cámara, así que no entré.",
    "waiting": "Pedí entrar y todavía no me admiten.",
    "joined": "Estoy dentro, pero no pude activar los subtítulos. Actívalos con el botón CC.",
    "left": "La reunión se cerró.",
}

Send = Callable[[str, dict[str, Any] | None], Awaitable[None]]


async def wait_for_start(
    slot: Slot, day: date, store: ScheduleStore, send: Send, now: Callable[[], datetime],
    *, tick: float = 5.0,
) -> bool:  # fmt: skip
    """False when the owner says not to enter."""
    fmt = Fmt(html=True)
    start, _ = slot.window(day)
    await send(
        f"🎙 {fmt.b(slot.course)}\nEntro a las {max(start, now().astimezone(start.tzinfo)):%H:%M} "
        "con micrófono y cámara apagados. No respondo asistencia ni preguntas.",
        skip_button(slot, day, "No entrar hoy"),
    )
    while now() < start - HEAD_START:
        if store.skipped(slot.number, day):
            return False
        await asyncio.sleep(tick)
    return not store.skipped(slot.number, day)


async def supervise(
    slot: Slot, day: date, store: ScheduleStore, receiver: Receiver, send: Send,
    stop: asyncio.Event, open_link: Callable[[str], bool], now: Callable[[], datetime],
    *, tick: float = 2.0,
) -> None:  # fmt: skip
    """Open the meeting, report the outcome once and stop at the end or when asked."""
    fmt = Fmt(html=True)
    course = fmt.b(slot.course)
    began, (_, end) = now(), slot.window(day)
    opened = await asyncio.to_thread(open_link, slot.link)
    if not opened:
        await send(f"⚠️ {course}\nNo pude abrir el navegador en la PC.", None)
    inside = warned = not opened
    while not stop.is_set():
        if store.skipped(slot.number, day) or now() > end + GRACE:
            stop.set()
            return
        if not inside and receiver.presence == "captions":
            inside = True
            await send(
                f"✅ {course}\nYa estoy dentro, con subtítulos.",
                skip_button(slot, day, "Salir de la clase"),
            )
        elif not inside and not warned and now() - began > PATIENCE:
            warned = True
            await send(f"⚠️ {course}\n{TROUBLE.get(receiver.presence, TROUBLE[''])}", None)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), tick)
