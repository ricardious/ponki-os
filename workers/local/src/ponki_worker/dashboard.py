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

from pydantic import ValidationError

from ponki_worker.academic.alerts import (
    active_notices,
    covered_by_uedi,
    kind_name,
    unmatched_notices,
    utcnow,
)
from ponki_worker.academic.session import SessionStore, write_private
from ponki_worker.academic.sync import Snapshot, SnapshotStore
from ponki_worker.agents import AgentPaths, AntigravityAdapter, OpenCodeAdapter, agent_problems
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
from ponki_worker.quizzes.practice import PracticeAnswer, QuizPracticeService
from ponki_worker.telegram import load_config as load_telegram_config

DEFAULT_BRIDGE_PORT = 8766
TOKEN_FILE = "dashboard.token"  # noqa: S105 - file name, not a secret
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
BRIDGE_VERSION = "0.7.0"

_MAX_HEADER_BYTES = 8 * 1024
_MAX_BODY_BYTES = 512 * 1024
_ORIGIN_RE = re.compile(
    r"^(?:https://[A-Za-z0-9.-]+(?::\d{1,5})?|http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?)$"
)
_PRACTICE_ITEM_RE = re.compile(r"^/local/practice/([A-Za-z0-9_-]{1,80})$")
_PRACTICE_ACTION_RE = re.compile(r"^/local/practice/([A-Za-z0-9_-]{1,80})/(draft|submit|reset)$")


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
            return active_notices(SnapshotStore(self.data_dir), NoticeStore(self.data_dir).all())
        except PonkiError:
            return []

    def _notes_store(self) -> NotesStore:
        return NotesStore(self.config_dir, self.data_dir)

    def _practice(self) -> QuizPracticeService:
        return QuizPracticeService(self.data_dir, notes_store=self._notes_store(), now=self.now)

    def health(self) -> dict[str, Any]:
        snapshot = self._snapshot()
        pending_practices = self._practice().list_worksheets()["pending_count"]
        return {
            "status": "ok",
            "version": BRIDGE_VERSION,
            "server_time": self.now().isoformat(),
            "snapshot_taken_at": snapshot.taken_at.isoformat() if snapshot else None,
            "pending_practices": pending_practices,
        }

    def practice_list(self) -> dict[str, Any]:
        return self._practice().list_worksheets()

    def practice_get(self, run_id: str) -> dict[str, Any] | None:
        return self._practice().get_worksheet(run_id)

    def practice_save_draft(
        self, run_id: str, answers: dict[str, PracticeAnswer]
    ) -> dict[str, Any]:
        return self._practice().save_draft(run_id, answers)

    def practice_submit(self, run_id: str, answers: dict[str, PracticeAnswer]) -> dict[str, Any]:
        attempt = self._practice().submit_attempt(run_id, answers, source="web")
        return {
            "attempt": attempt.model_dump(mode="json"),
            "worksheet": self._practice().get_worksheet(run_id),
        }

    def practice_reset(self, run_id: str) -> dict[str, Any]:
        return self._practice().reset_draft(run_id)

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
        settings = OpenCodeAdapter(paths).settings()
        primary_path = paths.config_dir / "agents" / "primary"
        primary = primary_path.read_text().strip() if primary_path.exists() else "opencode"
        models: dict[str, str | None] = {"opencode": settings.model if settings else None}
        try:
            models["antigravity"] = AntigravityAdapter(paths).model()
        except (OSError, ValueError):
            models["antigravity"] = None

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
                name: {
                    "ready": problem is None,
                    "problem": problem,
                    "primary": name == primary,
                    "model": models.get(name),
                    "variant": settings.variant if name == "opencode" and settings else None,
                }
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
    # Consumes the one-use secret of ``ponki dashboard open`` (ADR-0029); None: no pairing.
    pair: Callable[[str], bool] | None = None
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
                ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
                ("Access-Control-Allow-Headers", "Authorization, Content-Type"),
                ("Access-Control-Allow-Private-Network", "true"),
                ("Access-Control-Max-Age", "600"),
            ]
        return headers

    @staticmethod
    def _parse_practice_answers(body_bytes: bytes) -> dict[str, PracticeAnswer]:
        try:
            raw = json.loads(body_bytes.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            raise ConfigurationError("invalid JSON body") from None
        if not isinstance(raw, dict):
            raise ConfigurationError("body must be a JSON object")
        answers_obj = raw.get("answers", {})
        if not isinstance(answers_obj, dict):
            raise ConfigurationError("'answers' must be an object")
        parsed: dict[str, PracticeAnswer] = {}
        for qid, val in answers_obj.items():
            try:
                parsed[str(qid)] = PracticeAnswer.model_validate(val)
            except ValidationError:
                raise ConfigurationError(f"invalid answer payload for {qid}") from None
        return parsed

    def _pairs(self, body_bytes: bytes) -> bool:
        try:
            secret = json.loads(body_bytes)["secret"]
        except (ValueError, KeyError, TypeError):
            return False
        return isinstance(secret, str) and self.pair is not None and self.pair(secret)

    async def handle_request(
        self,
        method: str,
        path: str,
        headers: dict[str, str],
        body_bytes: bytes = b"",
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        host = headers.get("host", "")
        if host not in self._allowed_hosts():
            return 403, [], b'{"error":"forbidden host"}'

        origin = headers.get("origin", "").strip()
        if origin and origin not in self.allowed_origins:
            return 403, [], b'{"error":"origin not allowed"}'

        if method == "OPTIONS":
            return 204, self._cors_headers(origin, preflight=True), b""

        clean_path = path.split("?", 1)[0]
        cors = self._cors_headers(origin)
        action_match = _PRACTICE_ACTION_RE.fullmatch(clean_path)

        if method == "POST" and clean_path == "/local/pair":
            # The only call without the token: it is what a fresh browser lacks.
            if not origin or not self._pairs(body_bytes):
                return 401, cors, b'{"error":"unauthorized"}'
            return 200, cors, json.dumps({"token": self.token}).encode("utf-8")

        if method == "POST":
            if action_match is None:
                return 405, cors, b'{"error":"method not allowed"}'
        elif method != "GET":
            return 405, cors, b'{"error":"method not allowed"}'

        auth = headers.get("authorization", "")
        if not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), self.token):
            return 401, cors, b'{"error":"unauthorized"}'

        if method == "POST" and action_match is not None:
            run_id, action = action_match.group(1), action_match.group(2)
            try:
                if action == "reset":
                    payload: Any = self.data.practice_reset(run_id)
                else:
                    answers = self._parse_practice_answers(body_bytes)
                    if action == "draft":
                        payload = self.data.practice_save_draft(run_id, answers)
                    else:
                        payload = self.data.practice_submit(run_id, answers)
            except ConfigurationError as exc:
                code = 404 if "unknown practice run" in str(exc) else 400
                err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
                return code, cors, err
            return 200, cors, json.dumps(payload, ensure_ascii=False).encode("utf-8")

        if clean_path == "/local/health":
            payload = self.data.health()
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
        elif clean_path == "/local/practice":
            payload = self.data.practice_list()
        elif (item_match := _PRACTICE_ITEM_RE.fullmatch(clean_path)) is not None:
            found = self.data.practice_get(item_match.group(1))
            if found is None:
                return 404, cors, b'{"error":"practice run not found"}'
            payload = found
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
        body_bytes = b""
        if method == "POST":
            raw_len = headers.get("content-length", "0").strip()
            try:
                content_length = int(raw_len)
            except ValueError:
                await self._write_response(writer, 400, [], b'{"error":"invalid content-length"}')
                return
            if content_length < 0 or content_length > _MAX_BODY_BYTES:
                await self._write_response(writer, 413, [], b'{"error":"payload too large"}')
                return
            if content_length > 0:
                try:
                    body_bytes = await asyncio.wait_for(
                        reader.readexactly(content_length), timeout=5.0
                    )
                except (asyncio.IncompleteReadError, TimeoutError, OSError):
                    writer.close()
                    return
        status, extra_headers, body = await self.handle_request(method, path, headers, body_bytes)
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
