"""Short-lived Telegram draft jobs. Never persist prompts or replay paid work."""

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from secrets import token_hex
from time import monotonic

logger = logging.getLogger(__name__)
MAX_PENDING = 5
ACTIONS = {
    "pregunta": "Pregunta",
    "clase": "Clase",
    "hacer": "Borrador",
    "reactivar": "Reactivación",
    "corregir": "Corrección",
    "revisar": "Revisión",
}


def duration(seconds: float) -> str:
    minutes, rest = divmod(max(0, int(seconds)), 60)
    return f"{minutes:02}:{rest:02}"


@dataclass
class Process:
    action: str
    target: str
    id: str = field(default_factory=lambda: token_hex(4))
    created: float = field(default_factory=monotonic)
    started: float | None = None
    agent_started: float | None = None
    timeout: int = 0
    provider: str = ""
    stage: str = "En cola"
    stopping: bool = False
    finalizing: bool = False
    input_id: int | None = None

    def finish(self) -> None:
        # A cancellation requested before the local commit must win even when a
        # third-party coroutine swallowed CancelledError.
        if self.stopping:
            raise asyncio.CancelledError
        self.finalizing = True
        self.stage = "Enviando respuesta"

    def status(self) -> str:
        now = monotonic()
        label = f"#{self.id} · {ACTIONS[self.action]} · {self.target}"
        if self.started is None:
            return f"{label}\nEn espera · {duration(now - self.created)}"
        stage = "Deteniendo" if self.stopping else self.stage
        lines = [label, f"{stage} · {duration(now - self.started)}"]
        if self.agent_started is not None:
            lines.append(
                f"IA · {self.provider} · {duration(now - self.agent_started)}"
                f" / {duration(self.timeout)}"
            )
        if not self.finalizing and not self.stopping:
            lines.append(f"/detener {self.id}")
        return "\n".join(lines)

    def button(self) -> dict:
        return {
            "inline_keyboard": [
                [{"text": f"Detener #{self.id}", "callback_data": f"draft-stop:{self.id}"}]
            ]
        }


Work = Callable[[Process], Awaitable[None]]


class DraftProcesses:
    def __init__(self) -> None:
        self.active: Process | None = None
        self.pending: deque[tuple[Process, Work]] = deque()
        self.task: asyncio.Task[None] | None = None
        self._idle = asyncio.Event()
        self._idle.set()

    def submit(self, process: Process, run: Work) -> bool:
        if len(self.pending) >= MAX_PENDING:
            return False
        self._idle.clear()
        self.pending.append((process, run))
        self._advance()
        return True

    def _advance(self) -> None:
        if self.active or not self.pending:
            return
        self.active, run = self.pending.popleft()
        self.active.started = monotonic()
        self.active.stage = "Comprobando la tarea"
        self.task = asyncio.create_task(run(self.active))
        self.task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()):
            logger.warning("draft process failed: %s", type(error).__name__)
        self.active = None
        self.task = None
        self._advance()
        if not self.active:
            self._idle.set()

    def status(self, command: str, ref: str = "") -> str:
        waiting = [p for p, _ in self.pending]
        if command == "/cola":
            return (
                "\n\n".join(p.status() + f"\n/detener {p.id}" for p in waiting)
                or "La cola está vacía."
            )
        if ref:
            options = ([self.active] if self.active else []) + waiting
            return next(
                (p.status() for p in options if p.id == ref),
                "Ese proceso ya no está activo ni en cola.",
            )
        if not self.active:
            return "No hay procesos activos en el bot."
        return self.active.status() + f"\nEn cola: {len(waiting)} · /cola"

    async def stop(self, ref: str) -> str:
        if not ref:
            return "Usa /detener ID con el identificador de /procesos o /cola."
        for entry in self.pending:
            if entry[0].id == ref:
                self.pending.remove(entry)
                return f"Retiré #{ref} de la cola. No consumió cuota."
        proc = self.active
        task = self.task
        if not proc or proc.id != ref or not task or task.done():
            return "Ese proceso ya no está activo ni en cola."
        if proc.finalizing:
            return "El proceso ya está enviando la respuesta. Consulta /borradores."
        if proc.stopping:
            return f"Ya estoy deteniendo #{ref}."
        proc.stopping = True
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return f"Proceso #{ref} detenido. La IA pudo consumir cuota antes de detenerse."

    async def wait_idle(self) -> None:
        await self._idle.wait()

    async def close(self) -> None:
        self.pending.clear()
        if self.task and self.active:
            if not self.active.stopping:
                self.active.stopping = True
                self.task.cancel()
            await self.wait_idle()
