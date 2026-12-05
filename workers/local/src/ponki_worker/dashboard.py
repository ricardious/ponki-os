"""Read-only loopback HTTP bridge for the local academic dashboard (ADR-0025).

Listens strictly on 127.0.0.1, requires a private 0600 bearer token, validates Host against
DNS rebinding and enforces an explicit Origin allowlist (with Private Network Access preflight
support so an HTTPS dashboard on Vercel/Cloudflare Pages can read local academic data without
ever uploading it to Neon). Uses Python stdlib asyncio only: zero extra dependencies.
"""

import asyncio
import hmac
import json
import re
import secrets
import stat
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Any

from ponki_worker.academic.alerts import covered_by_uedi, kind_name, unmatched_notices, utcnow
from ponki_worker.academic.session import SessionStore, write_private
from ponki_worker.academic.sync import Snapshot, SnapshotStore
from ponki_worker.agents import AgentPaths, agent_problems
from ponki_worker.classes.notices import Notice, NoticeStore
from ponki_worker.classes.transcript import ClassStore
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.notes import (
    NoteCourse,
    NotesStore,
    build_weekly_plan,
    format_weekly_plan,
    scan_course,
)
from ponki_worker.telegram import load_config as load_telegram_config

DEFAULT_BRIDGE_PORT = 8766
TOKEN_FILE = "dashboard.token"  # noqa: S105 - file name, not a secret
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
BRIDGE_VERSION = "0.6.0"

_MAX_HEADER_BYTES = 8 * 1024
_ORIGIN_RE = re.compile(
    r"^(?:https://[A-Za-z0-9.-]+(?::\d{1,5})?|http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?)$"
)


def validate_origin(origin: str) -> str:
    cleaned = origin.strip().rstrip("/")
    if not _ORIGIN_RE.fullmatch(cleaned):
        raise ConfigurationError(
            f"invalid origin {origin!r}: use https://domain or http://127.0.0.1:port"
        )
    return cleaned


def load_bridge_token(config_dir: Path, *, create: bool = False) -> str:
    """Private pairing secret for the local dashboard bridge (0600)."""
    path = config_dir / TOKEN_FILE
    try:
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise ConfigurationError(f"{path} must be private: chmod 600 {path}")
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        if not create:
            raise ConfigurationError(
                "no dashboard bridge token yet; run: ponki dashboard token"
            ) from None
        token = secrets.token_urlsafe(32)
        write_private(path, token + "\n")
    if len(token) < 32:
        raise ConfigurationError(f"{path} is not a valid token")
    return token


@dataclass(slots=True)
class LocalAcademicData:
    """Read-only view over local academic files, Obsidian vault and integration status."""

    config_dir: Path
    data_dir: Path
    now: Callable[[], datetime] = utcnow
    check_agents: Callable[[AgentPaths], Awaitable[dict[str, str | None]]] = agent_problems

    def _snapshot(self) -> Snapshot | None:
        try:
            return SnapshotStore(self.data_dir).load()
        except PonkiError:
            return None

    def _notices(self) -> list[Notice]:
        try:
            return NoticeStore(self.data_dir).all()
        except PonkiError:
            return []

    def _notes_store(self) -> NotesStore:
        return NotesStore(self.config_dir, self.data_dir)

    def health(self) -> dict[str, Any]:
        snapshot = self._snapshot()
        return {
            "status": "ok",
            "version": BRIDGE_VERSION,
            "server_time": self.now().isoformat(),
            "snapshot_taken_at": snapshot.taken_at.isoformat() if snapshot else None,
        }

    def courses(self) -> dict[str, Any]:
        now = self.now()
        snapshot = self._snapshot()
        notices = self._notices()
        store = self._notes_store()
        items: list[dict[str, Any]] = []
        for course in snapshot.courses if snapshot else ():
            note_course = NoteCourse(course.id, course.name)
            knowledge = scan_course(store, note_course, snapshot=snapshot, notices=notices, now=now)
            pending_tasks = sum(1 for a in course.assignments if a.status != "submitted")
            next_exam = next((u for u in knowledge.upcoming if u.is_exam), None)
            items.append(
                {
                    "id": course.id,
                    "name": course.name,
                    "folder": note_course.folder,
                    "prefix": note_course.prefix,
                    "assignments_total": len(course.assignments),
                    "assignments_pending": pending_tasks,
                    "materials_count": len(course.materials),
                    "grades": [
                        {
                            "id": g.id,
                            "name": g.name,
                            "grade": g.grade,
                            "maximum": g.maximum,
                            "feedback": g.feedback,
                        }
                        for g in course.grades
                    ],
                    "knowledge": {
                        "concepts_total": len(knowledge.concepts),
                        "concepts_reviewed": len(knowledge.gaps.reviewed_concepts),
                        "concepts_unverified": len(knowledge.gaps.unverified_concepts),
                        "concepts_unpracticed": len(knowledge.gaps.unpracticed_concepts),
                        "proposals": len(knowledge.gaps.proposals),
                        "sources": len(knowledge.sources),
                    },
                    "next_exam": (
                        {
                            "title": next_exam.title,
                            "when": next_exam.when.isoformat(),
                            "source": next_exam.source,
                            "timed": next_exam.timed,
                        }
                        if next_exam is not None
                        else None
                    ),
                }
            )
        return {
            "snapshot_taken_at": snapshot.taken_at.isoformat() if snapshot else None,
            "courses": items,
        }

    def tasks(self) -> dict[str, Any]:
        now = self.now()
        snapshot = self._snapshot()
        notices = self._notices()
        items: list[dict[str, Any]] = []
        for course in snapshot.courses if snapshot else ():
            for task in course.assignments:
                items.append(
                    {
                        "id": f"assign:{task.id}",
                        "assignment_id": task.id,
                        "course_id": course.id,
                        "course": course.name,
                        "title": task.name,
                        "kind": "Tarea",
                        "source": "UEDi",
                        "status": task.status,
                        "due": task.due.isoformat() if task.due else None,
                        "timed": True,
                        "overdue": bool(task.due and task.due < now and task.status != "submitted"),
                        "quote": None,
                    }
                )
        for notice in unmatched_notices(snapshot, notices):
            items.append(
                {
                    "id": f"class:{notice.number}",
                    "assignment_id": None,
                    "course_id": None,
                    "course": notice.course,
                    "title": notice.what,
                    "kind": notice.kind.capitalize(),
                    "source": "Clase",
                    "status": "announced",
                    "due": notice.when.isoformat(),
                    "timed": notice.timed,
                    "overdue": notice.when < now,
                    "quote": notice.quote,
                }
            )
        items.sort(key=lambda item: (item["due"] is None, item["due"] or "", item["title"]))
        deduped_notices = [
            {
                "number": n.number,
                "course": n.course,
                "what": n.what,
                "matched_uedi": covered_by_uedi(n, snapshot),
            }
            for n in notices
            if covered_by_uedi(n, snapshot) is not None
        ]
        return {
            "snapshot_taken_at": snapshot.taken_at.isoformat() if snapshot else None,
            "tasks": items,
            "deduplicated_notices": deduped_notices,
        }

    def calendar(self) -> dict[str, Any]:
        now = self.now()
        snapshot = self._snapshot()
        notices = self._notices()
        store = self._notes_store()
        plan = build_weekly_plan(snapshot, now, notices=notices, store=store)
        plan_text = format_weekly_plan(snapshot, now, notices=notices, store=store)

        events: list[dict[str, Any]] = []
        for course in snapshot.courses if snapshot else ():
            for task in course.assignments:
                if task.due and task.status != "submitted":
                    events.append(
                        {
                            "id": f"assign:{task.id}",
                            "when": task.due.isoformat(),
                            "timed": True,
                            "course": course.name,
                            "title": task.name,
                            "kind": "Tarea",
                            "source": "UEDi",
                            "is_exam": False,
                        }
                    )
        for event in (snapshot.events or []) if snapshot else ():
            if event.module != "assign":
                events.append(
                    {
                        "id": f"event:{event.id}",
                        "when": event.when.isoformat(),
                        "timed": True,
                        "course": event.course,
                        "title": event.name,
                        "kind": kind_name(event.module).capitalize(),
                        "source": "UEDi",
                        "is_exam": event.module == "quiz",
                    }
                )
        for notice in unmatched_notices(snapshot, notices):
            events.append(
                {
                    "id": f"class:{notice.number}",
                    "when": notice.when.isoformat(),
                    "timed": notice.timed,
                    "course": notice.course,
                    "title": notice.what,
                    "kind": notice.kind.capitalize(),
                    "source": "Clase",
                    "is_exam": notice.kind == "examen",
                }
            )
        events.sort(key=lambda e: (e["when"], e["title"]))

        return {
            "snapshot_taken_at": snapshot.taken_at.isoformat() if snapshot else None,
            "events": events,
            "weekly_plan": {
                "start": plan.start.isoformat(),
                "end": plan.end.isoformat(),
                "is_empty": plan.is_empty,
                "text": plan_text,
                "schedule": [
                    {"day": block.day.isoformat(), "items": list(block.items)}
                    for block in plan.schedule
                ],
                "courses": [
                    {
                        "course": cp.short_name,
                        "next_exam": (
                            {
                                "title": cp.next_exam.title,
                                "when": cp.next_exam.when.isoformat(),
                            }
                            if cp.next_exam
                            else None
                        ),
                        "upcoming_count": len(cp.upcoming),
                    }
                    for cp in plan.courses
                ],
            },
        }

    def knowledge(self) -> dict[str, Any]:
        now = self.now()
        snapshot = self._snapshot()
        notices = self._notices()
        store = self._notes_store()
        courses_out: list[dict[str, Any]] = []
        for course in snapshot.courses if snapshot else ():
            note_course = NoteCourse(course.id, course.name)
            k = scan_course(store, note_course, snapshot=snapshot, notices=notices, now=now)
            if k.is_empty:
                continue
            courses_out.append(
                {
                    "course_id": course.id,
                    "course_name": course.name,
                    "prefix": note_course.prefix,
                    "map_name": k.map_name,
                    "available_maps": list(k.available_maps),
                    "concepts": [
                        {
                            "title": c.title,
                            "name": c.name,
                            "estado": c.estado,
                            "verificacion": c.verificacion,
                            "requires": list(c.requires),
                            "part_of": list(c.part_of),
                            "sources": list(c.sources),
                            "owner_note": c.owner_note,
                        }
                        for c in k.concepts
                    ],
                    "sources": [
                        {
                            "title": s.title,
                            "archivo": s.archivo,
                            "kind": s.kind,
                            "detail": s.detail,
                            "estado": s.estado,
                        }
                        for s in k.sources
                    ],
                    "gaps": {
                        "needs_attention": k.gaps.needs_attention,
                        "unverified_concepts": list(k.gaps.unverified_concepts),
                        "draft_concepts": list(k.gaps.draft_concepts),
                        "reviewed_concepts": list(k.gaps.reviewed_concepts),
                        "unpracticed_concepts": list(k.gaps.unpracticed_concepts),
                        "missing_prerequisites": [
                            {"name": name, "required_by": list(deps)}
                            for name, deps in k.gaps.missing_prerequisites
                        ],
                        "proposals": [
                            {"title": p.title, "target": p.target} for p in k.gaps.proposals
                        ],
                        "exercises_count": len(k.exercises),
                        "questions_count": k.gaps.total_questions,
                    },
                }
            )
        return {
            "vault": str(store.vault),
            "courses": courses_out,
        }

    async def integrations(self) -> dict[str, Any]:
        snapshot = self._snapshot()
        session_path = SessionStore(self.config_dir).path
        try:
            telegram_ok = load_telegram_config(self.config_dir) is not None
            telegram_error = None
        except PonkiError as exc:
            telegram_ok = False
            telegram_error = str(exc)

        rclone_conf = self.config_dir / "rclone.conf"
        transcripts_dir = ClassStore(self.data_dir).directory
        transcripts_count = (
            len(list(transcripts_dir.glob("*.json"))) if transcripts_dir.is_dir() else 0
        )
        notices_count = len(self._notices())

        store = self._notes_store()
        vault_exists = store.vault.is_dir()
        paths = AgentPaths(self.config_dir, self.data_dir)
        problems = await self.check_agents(paths)

        return {
            "uedi": {
                "configured": session_path.is_file(),
                "snapshot_taken_at": snapshot.taken_at.isoformat() if snapshot else None,
                "courses_count": len(snapshot.courses) if snapshot else 0,
                "warnings_count": len(snapshot.warnings) if snapshot else 0,
            },
            "telegram": {
                "configured": telegram_ok,
                "error": telegram_error,
            },
            "drive_classes": {
                "rclone_configured": rclone_conf.is_file(),
                "saved_transcripts": transcripts_count,
                "announced_dates": notices_count,
            },
            "obsidian": {
                "vault_path": str(store.vault),
                "vault_exists": vault_exists,
            },
            "agents": {
                name: {"ready": problem is None, "problem": problem}
                for name, problem in problems.items()
            },
        }


@dataclass
class DashboardBridgeServer:
    """Loopback-only HTTP server exposing LocalAcademicData over /local/*."""

    data: LocalAcademicData
    token: str
    port: int = DEFAULT_BRIDGE_PORT
    allowed_origins: tuple[str, ...] = field(default_factory=lambda: DEFAULT_ORIGINS)
    _server: asyncio.Server | None = field(default=None, init=False, repr=False)

    def _allowed_hosts(self) -> set[str]:
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _cors_headers(self, origin: str, *, preflight: bool = False) -> list[tuple[str, str]]:
        if not origin:
            return []
        headers = [
            ("Access-Control-Allow-Origin", origin),
            ("Vary", "Origin"),
        ]
        if preflight:
            headers += [
                ("Access-Control-Allow-Methods", "GET, OPTIONS"),
                ("Access-Control-Allow-Headers", "Authorization"),
                ("Access-Control-Allow-Private-Network", "true"),
                ("Access-Control-Max-Age", "600"),
            ]
        return headers

    async def handle_request(
        self, method: str, path: str, headers: dict[str, str]
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        host = headers.get("host", "")
        if host not in self._allowed_hosts():
            return 403, [], b'{"error":"forbidden host"}'

        origin = headers.get("origin", "").strip()
        if origin and origin not in self.allowed_origins:
            return 403, [], b'{"error":"origin not allowed"}'

        if method == "OPTIONS":
            return 204, self._cors_headers(origin, preflight=True), b""

        if method != "GET":
            return 405, self._cors_headers(origin), b'{"error":"method not allowed"}'

        auth = headers.get("authorization", "")
        if not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), self.token):
            return 401, self._cors_headers(origin), b'{"error":"unauthorized"}'

        clean_path = path.split("?", 1)[0]
        cors = self._cors_headers(origin)
        if clean_path == "/local/health":
            payload: Any = self.data.health()
        elif clean_path == "/local/courses":
            payload = self.data.courses()
        elif clean_path == "/local/tasks":
            payload = self.data.tasks()
        elif clean_path == "/local/calendar":
            payload = self.data.calendar()
        elif clean_path == "/local/knowledge":
            payload = self.data.knowledge()
        elif clean_path == "/local/integrations":
            payload = await self.data.integrations()
        else:
            return 404, cors, b'{"error":"not found"}'

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return 200, cors, body

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, OSError):
            writer.close()
            return
        if len(raw) > _MAX_HEADER_BYTES:
            await self._write_response(writer, 431, [], b'{"error":"headers too large"}')
            return
        lines = raw.decode("latin-1", errors="replace").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) < 2:
            await self._write_response(writer, 400, [], b'{"error":"bad request"}')
            return
        method, path = parts[0], parts[1]
        headers: dict[str, str] = {}
        for item in lines[1:]:
            if ":" in item:
                k, v = item.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        status, extra_headers, body = await self.handle_request(method, path, headers)
        await self._write_response(writer, status, extra_headers, body)

    async def _write_response(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        extra_headers: list[tuple[str, str]],
        body: bytes,
    ) -> None:
        try:
            reason = HTTPStatus(status).phrase
        except ValueError:
            reason = "Error"
        head = [
            f"HTTP/1.1 {status} {reason}",
            "Content-Type: application/json; charset=utf-8",
            f"Content-Length: {len(body)}",
            "Cache-Control: no-store",
            "Connection: close",
            *(f"{k}: {v}" for k, v in extra_headers),
        ]
        try:
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + body)
            await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()

    async def start(self) -> int:
        self._server = await asyncio.start_server(
            self._handle_connection, host="127.0.0.1", port=self.port
        )
        sockets = self._server.sockets
        if sockets:
            self.port = int(sockets[0].getsockname()[1])
        return self.port

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None


def resolve_origins(extra: Iterable[str] = ()) -> tuple[str, ...]:
    out = list(DEFAULT_ORIGINS)
    for raw in extra:
        clean = validate_origin(raw)
        if clean not in out:
            out.append(clean)
    return tuple(out)
