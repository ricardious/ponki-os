"""Local snapshot of courses, assignments, grades and materials. Moodle text is untrusted."""

import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_worker.academic.moodle import (
    MoodleClient,
    MoodleError,
    MoodleSessionError,
    MoodleUnavailableError,
)
from ponki_worker.academic.session import write_private
from ponki_worker.agents.base import clean_text
from ponki_worker.errors import ConfigurationError

# Older assignments keep their known status: asking costs one request each.
SETTLED_AFTER = timedelta(days=60)
TIMELINE_PAST = timedelta(days=30)
TIMELINE_PAGE = 50  # Moodle's maximum
TIMELINE_MAX_PAGES = 10


class Assignment(BaseModel):
    id: int
    name: str
    description: str = ""
    due: AwareDatetime | None = None
    cutoff: AwareDatetime | None = None
    status: str = "unknown"  # Moodle's own: new, draft, submitted, reopened


class Grade(BaseModel):
    id: int
    name: str
    grade: str
    maximum: float | None = None
    feedback: str = ""


class Material(BaseModel):
    module_id: int
    module: str
    path: str
    size: int
    modified: int
    url: str


class Course(BaseModel):
    id: int
    name: str
    enddate: AwareDatetime | None = None
    assignments: list[Assignment] = []
    grades: list[Grade] = []
    materials: list[Material] = []


class Event(BaseModel):
    """One pending activity of the dashboard timeline: quizzes, forums, assignments..."""

    id: int
    name: str
    course_id: int | None = None
    course: str = ""
    module: str = ""
    when: AwareDatetime


class Snapshot(BaseModel):
    taken_at: AwareDatetime
    courses: list[Course]
    events: list[Event] | None = None  # None: never read
    warnings: list[str] = []


class CourseVisibility(BaseModel):
    overrides: dict[int, bool] = {}

    def visible(self, course: Course, now: datetime) -> bool:
        return self.overrides.get(course.id, course.enddate is None or course.enddate > now)

    def active(self, snapshot: Snapshot) -> Snapshot:
        courses = [c for c in snapshot.courses if self.visible(c, snapshot.taken_at)]
        ids = {c.id for c in courses}
        hidden = {c.id for c in snapshot.courses} - ids
        names = {c.name.casefold() for c in snapshot.courses if c.id in hidden}
        names -= {c.name.casefold() for c in courses}
        events = snapshot.events
        if events is not None:
            events = [
                e
                for e in events
                if (e.course_id not in hidden if e.course_id else e.course.casefold() not in names)
            ]
        return snapshot.model_copy(update={"courses": courses, "events": events})


class SnapshotStore:
    def __init__(self, data_dir: Path) -> None:
        self.directory = data_dir / "academic"
        self.path = self.directory / "snapshot.json"
        self.materials = self.directory / "materials"

    @property
    def visibility_path(self) -> Path:
        return self.directory / "course-visibility.json"

    def visibility(self) -> CourseVisibility:
        try:
            return CourseVisibility.model_validate_json(self.visibility_path.read_bytes())
        except FileNotFoundError:
            return CourseVisibility()
        except (OSError, ValidationError):
            raise ConfigurationError("No pude leer las preferencias de cursos.") from None

    def set_visible(self, course: Course, visible: bool) -> None:
        prefs = self.visibility()
        prefs.overrides[course.id] = visible
        try:
            write_private(self.visibility_path, prefs.model_dump_json())
        except OSError:
            raise ConfigurationError("No pude guardar las preferencias de cursos.") from None

    def load(self) -> Snapshot | None:
        snapshot = self.load_all()
        return self.visibility().active(snapshot) if snapshot else None

    def save_assignments(self, updated: Snapshot) -> None:
        # A lightweight refresh only sees active courses. Keep the full library on disk.
        full = self.load_all()
        if full is None or full.taken_at != updated.taken_at:
            return
        assignments = {c.id: c.assignments for c in updated.courses}
        for course in full.courses:
            if course.id in assignments:
                course.assignments = assignments[course.id]
        self.save(full)

    def load_all(self) -> Snapshot | None:
        try:
            return Snapshot.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValidationError):
            raise ConfigurationError(
                f"{self.path} is unreadable; run: ponki academic purge"
            ) from None

    def save(self, snapshot: Snapshot) -> None:
        write_private(self.path, snapshot.model_dump_json(indent=2))


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "li", "div", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def plain(value: object) -> str:
    parser = _Text()
    parser.feed(str(value or ""))
    parser.close()
    lines = (" ".join(line.split()) for line in clean_text("".join(parser.parts)).splitlines())
    return "\n".join(line for line in lines if line)


def _when(value: object) -> datetime | None:
    return datetime.fromtimestamp(int(value), UTC) if isinstance(value, int) and value else None


async def synchronize(
    client: MoodleClient,
    user_id: int,
    previous: Snapshot | None,
    *,
    include_finished: bool = False,
    visibility: CourseVisibility | None = None,
    now: datetime | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> Snapshot:
    """Read everything again. A part that fails keeps its previous value plus a warning."""
    now = now or datetime.now(UTC)
    before = {c.id: c for c in previous.courses} if previous else {}
    warnings: list[str] = []

    async def part[T](label: str, old: T, load: Callable[[], Awaitable[T]]) -> T:
        try:
            return await load()
        except (MoodleSessionError, MoodleUnavailableError):
            raise
        except MoodleError as exc:
            warnings.append(f"{label}: {exc}")
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            warnings.append(f"{label}: unexpected response ({type(exc).__name__})")
        return old

    try:
        enrolled = [
            (int(c["id"]), plain(c["fullname"]), _when(c.get("enddate")))
            for c in await client.call("core_enrol_get_users_courses", userid=user_id)
        ]
    except (KeyError, TypeError, ValueError, AttributeError):
        raise MoodleError("core_enrol_get_users_courses: unexpected response") from None

    courses = []
    visibility = visibility or CourseVisibility()
    settled = None if include_finished else now - SETTLED_AFTER
    for number, (course_id, name, end) in enumerate(enrolled, 1):
        old = before.get(course_id, Course(id=course_id, name=name))
        old = old.model_copy(update={"name": name, "enddate": end})
        if not include_finished and not visibility.visible(old, now):
            courses.append(old)
            continue
        progress(f"{number}/{len(enrolled)} {name}")
        courses.append(
            Course(
                id=course_id,
                name=name,
                enddate=end,
                assignments=await part(
                    f"{name}, assignments",
                    old.assignments,
                    lambda cid=course_id, o=old: _assignments(client, cid, o, part, settled),
                ),
                grades=await part(
                    f"{name}, grades",
                    old.grades,
                    lambda cid=course_id: _grades(client, cid, user_id),
                ),
                materials=await part(
                    f"{name}, materials",
                    old.materials,
                    lambda cid=course_id: _materials(client, cid),
                ),
            )
        )
    events = await part(
        "dashboard timeline",
        previous.events if previous else None,
        lambda: _timeline(client, now - TIMELINE_PAST),
    )
    return Snapshot(taken_at=now, courses=courses, events=events, warnings=warnings)


async def _timeline(client: MoodleClient, since: datetime) -> list[Event] | None:
    found: dict[int, Event] = {}
    after = 0
    for _ in range(TIMELINE_MAX_PAGES):
        page = await client.call(
            "core_calendar_get_action_events_by_timesort",
            timesortfrom=int(since.timestamp()),
            aftereventid=after,
            limitnum=TIMELINE_PAGE,
            limittononsuspendedevents=1,
        )
        events = page["events"]
        for item in events:
            found[int(item["id"])] = Event(
                id=item["id"],
                name=plain(item.get("activityname") or item["name"]),
                course_id=(item.get("course") or {}).get("id") or item.get("courseid"),
                course=plain((item.get("course") or {}).get("fullname")),
                module=plain(item.get("modulename")),
                when=datetime.fromtimestamp(item["timesort"], UTC),
            )
        if len(events) < TIMELINE_PAGE:
            return list(found.values())
        after = int(events[-1]["id"])
    raise MoodleError("too many events")


async def _assignments(
    client: MoodleClient,
    course_id: int,
    old: Course,
    part: Callable[..., Awaitable[Any]],
    settled: datetime | None,
) -> list[Assignment]:
    data = await client.call("mod_assign_get_assignments", **{"courseids[0]": course_id})
    known = {a.id: a.status for a in old.assignments}
    found = []
    for course in data["courses"]:
        for item in course["assignments"]:
            assign_id, name = int(item["id"]), plain(item["name"])
            due, cutoff = _when(item.get("duedate")), _when(item.get("cutoffdate"))
            last = max((d for d in (due, cutoff) if d), default=None)
            current = known.get(assign_id, "unknown")
            skip = settled and last and last < settled and current != "unknown"

            async def status(assign_id: int = assign_id) -> str:
                reply = await client.call("mod_assign_get_submission_status", assignid=assign_id)
                attempt = reply.get("lastattempt") or {}
                submission = attempt.get("submission") or attempt.get("teamsubmission") or {}
                return plain(submission.get("status") or "new")

            found.append(
                Assignment(
                    id=assign_id,
                    name=name,
                    description=plain(item.get("intro")),
                    due=due,
                    cutoff=cutoff,
                    status=current if skip else await part(f"{name}, status", current, status),
                )
            )
    return found


async def _grades(client: MoodleClient, course_id: int, user_id: int) -> list[Grade]:
    data = await client.call("gradereport_user_get_grade_items", courseid=course_id, userid=user_id)
    return [
        Grade(
            id=int(item["id"]),
            name=plain(item.get("itemname")) or f"Total ({item['itemtype']})",
            grade=plain(item.get("gradeformatted")) or "-",
            maximum=item.get("grademax"),
            feedback=plain(item.get("feedback")),
        )
        for user in data["usergrades"]
        if user["userid"] == user_id  # never keep anybody else's grades
        for item in user["gradeitems"]
    ]


async def _materials(client: MoodleClient, course_id: int) -> list[Material]:
    sections = await client.call("core_course_get_contents", courseid=course_id)
    return [
        Material(
            module_id=int(module["id"]),
            module=plain(module["name"]),
            path=f"{content.get('filepath') or '/'}{content['filename']}".lstrip("/"),
            size=int(content.get("filesize") or 0),
            modified=int(content.get("timemodified") or 0),
            url=content["fileurl"],
        )
        for section in sections
        for module in section["modules"]
        for content in module.get("contents") or []
        if content.get("type") == "file"
        and content.get("fileurl")
        and client.is_site_file(content["fileurl"])
    ]


ChangeKind = Literal[
    "event_new",
    "event_date_changed",
    "new_course",
    "new_assignment",
    "due_changed",
    "instructions_changed",
    "status_changed",
    "grade_updated",
    "file_updated",
]


@dataclass(frozen=True, slots=True)
class SyncChange:
    """One structured difference between two UEDi snapshots. Never carries grade values."""

    course: str
    kind: ChangeKind
    title: str = ""
    detail: str = ""
    when: datetime | None = None

    def to_english(self) -> str:
        match self.kind:
            case "event_new":
                return f"{self.course}: new on the dashboard: {self.title}"
            case "event_date_changed":
                return f"{self.course}: date changed for {self.title}"
            case "new_course":
                return f"{self.course}: new course"
            case "new_assignment":
                return f"{self.course}: new assignment {self.title}"
            case "due_changed":
                return f"{self.course}: due date changed for {self.title}"
            case "instructions_changed":
                return f"{self.course}: instructions changed for {self.title}"
            case "status_changed":
                return f"{self.course}: {self.title} is now {self.detail}"
            case "grade_updated":
                return f"{self.course}: grade updated for {self.title}"
            case "file_updated":
                return f"{self.course}: new or updated file {self.title}"


def collect_changes(old: Snapshot | None, new: Snapshot) -> list[SyncChange]:
    """Structured differences; empty on the first synchronization."""
    if old is None:
        return []
    before = {c.id: c for c in old.courses}
    changes: list[SyncChange] = []
    if old.events is not None:
        seen_events = {e.id: e.when for e in old.events}
        for event in new.events or []:
            if event.module == "assign" or seen_events.get(event.id) == event.when:
                continue  # assignments are compared below
            kind: ChangeKind = "event_date_changed" if event.id in seen_events else "event_new"
            changes.append(
                SyncChange(course=event.course, kind=kind, title=event.name, when=event.when)
            )
    for course in new.courses:
        previous = before.get(course.id)
        if previous is None:
            changes.append(SyncChange(course=course.name, kind="new_course"))
            continue
        tasks = {a.id: a for a in previous.assignments}
        for task in course.assignments:
            seen = tasks.get(task.id)
            if seen is None:
                changes.append(
                    SyncChange(
                        course=course.name, kind="new_assignment", title=task.name, when=task.due
                    )
                )
                continue
            if seen.due != task.due:
                changes.append(
                    SyncChange(
                        course=course.name, kind="due_changed", title=task.name, when=task.due
                    )
                )
            if seen.description != task.description:
                changes.append(
                    SyncChange(course=course.name, kind="instructions_changed", title=task.name)
                )
            if seen.status != task.status:
                changes.append(
                    SyncChange(
                        course=course.name,
                        kind="status_changed",
                        title=task.name,
                        detail=task.status,
                    )
                )
        grades = {g.id: (g.grade, g.feedback) for g in previous.grades}
        changes += [
            SyncChange(course=course.name, kind="grade_updated", title=g.name)
            for g in course.grades
            if grades.get(g.id, ("-", "")) != (g.grade, g.feedback)
        ]
        files = {(m.module_id, m.path): (m.size, m.modified) for m in previous.materials}
        changes += [
            SyncChange(course=course.name, kind="file_updated", title=clean_text(m.path))
            for m in course.materials
            if files.get((m.module_id, m.path)) != (m.size, m.modified)
        ]
    return changes


def describe_changes(old: Snapshot | None, new: Snapshot) -> list[str]:
    """Human-readable differences; nothing on the first synchronization."""
    return [change.to_english() for change in collect_changes(old, new)]


def _component(text: str) -> str:
    """One safe path component: no separators, control characters or leading dots."""
    name = re.sub(r'[/\\:*?"<>|\n\t]', "_", clean_text(text)).strip(". ")
    if len(name.encode()) > 150:
        stem, dot, suffix = name.rpartition(".")
        tail = dot + suffix if stem and len(suffix.encode()) <= 10 else ""
        name = name.encode()[: 150 - len(tail.encode())].decode(errors="ignore") + tail
    return name or "_"


def material_path(root: Path, course: Course, material: Material) -> Path:
    folder = root / f"{course.id} {_component(course.name)}"
    folder /= f"{material.module_id} {_component(material.module)}"
    return folder.joinpath(*(_component(p) for p in material.path.split("/") if p))


async def download_materials(
    client: MoodleClient, course: Course, root: Path
) -> tuple[int, int, list[str]]:
    """Download what is missing or changed: (downloaded, already up to date, problems)."""
    downloaded = current = 0
    problems = []
    for material in course.materials:
        target = material_path(root, course, material)
        try:
            if target.is_file():
                info = target.stat()
                same_size = not material.size or info.st_size == material.size
                if same_size and int(info.st_mtime) == material.modified:
                    current += 1
                    continue
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            await client.download(material.url, target, expected_size=material.size)
            os.utime(target, (material.modified, material.modified))
            downloaded += 1
        except (MoodleSessionError, MoodleUnavailableError):
            raise
        except MoodleError as exc:
            problems.append(f"{clean_text(material.path)}: {exc}")
        except OSError as exc:
            problems.append(f"{clean_text(material.path)}: {type(exc).__name__}")
    return downloaded, current, problems
