"""Submit files to one Moodle assignment, once, after the owner confirms (ADR-0012).

Moodle 4.5 facts this relies on: the draft area replaces every submitted file; without drafts,
saving already submits; save and submit report refusals as warnings, not errors; the accepted
file types are not checked when saving through the web service, so they are checked here.
"""

import hashlib
import json
import mimetypes
import re
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from ponki_worker.academic.moodle import (
    MAX_FILE_BYTES,
    READ_FUNCTIONS,
    MoodleClient,
    MoodleError,
    MoodleSessionError,
    MoodleUnavailableError,
)
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import plain
from ponki_worker.errors import ConfigurationError

WRITE_FUNCTIONS = frozenset({"mod_assign_save_submission", "mod_assign_submit_for_grading"})
MAX_FILES = 20
# Plugins other than files would be emptied or left inconsistent by a files-only save.
ALLOWED_PLUGINS = frozenset({"file", "comments"})


class Outcome(StrEnum):
    CONFIRMED = "CONFIRMED"
    NOT_SENT = "NOT_SENT"
    DRAFT = "DRAFT"
    UNCERTAIN = "UNCERTAIN"


class MoodleWriter(MoodleClient):
    allowed = READ_FUNCTIONS | WRITE_FUNCTIONS

    async def upload(self, files: list["LocalFile"]) -> int:
        """Into the owner's private draft area. Nothing is submitted by this."""
        token = {"token": self._token.get_secret_value(), "filearea": "draft", "itemid": "0"}
        fields = [(f"file_{n}", (f.name, f.data)) for n, f in enumerate(files)]
        result = await self._post("webservice/upload.php", "upload", token, fields)
        if not isinstance(result, list) or len(result) != len(files):
            raise MoodleError("upload: unexpected answer")
        if any("error" in item or "errortype" in item for item in result):
            raise MoodleError("upload: a file was refused")
        item_ids = {item.get("itemid") for item in result}
        if len(item_ids) != 1 or not isinstance(next(iter(item_ids)), int):
            raise MoodleError("upload: files landed in different areas")
        return int(next(iter(item_ids)))


@dataclass(frozen=True, slots=True)
class LocalFile:
    name: str
    data: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass(slots=True)
class Plan:
    """Everything the owner confirms. Built from live Moodle data only."""

    assignment_id: int
    course: str
    name: str
    due: datetime | None
    cutoff: datetime | None
    drafts: bool
    files: list[LocalFile]
    current: list[str]
    status: str
    modified: int
    problems: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)


def read_files(paths: list[Path]) -> list[LocalFile]:
    """Copy into memory once: what is shown, hashed and sent is the same bytes."""
    if not paths or len(paths) > MAX_FILES:
        raise ConfigurationError(f"give between 1 and {MAX_FILES} files")
    found = []
    for path in paths:
        if not path.is_file():
            raise ConfigurationError(f"{path.name}: not a regular file")
        with path.open("rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ConfigurationError(f"{path.name}: larger than {MAX_FILE_BYTES // 2**20} MiB")
        if not data:
            raise ConfigurationError(f"{path.name}: empty file")
        found.append(LocalFile(path.name, data))
    if len({f.name for f in found}) != len(found):
        raise ConfigurationError("two files have the same name")
    return found


def _submission(status: dict[str, Any]) -> dict[str, Any]:
    attempt = status.get("lastattempt") or {}
    return attempt.get("submission") or {}


def submitted_files(status: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for plugin in _submission(status).get("plugins") or []
        if plugin.get("type") == "file"
        for area in plugin.get("fileareas") or []
        for item in area.get("files") or []
    ]


def _accepts(types: str, filename: str) -> bool | None:
    """``None``: the rule uses Moodle type groups that cannot be checked here."""
    tokens = [t.lower() for t in re.split(r"[\s,;]+", types) if t]
    if not tokens or "*" in tokens:
        return True
    suffix = Path(filename).suffix.lower()
    mime = mimetypes.guess_type(filename)[0] or ""
    if any((t.startswith(".") and t == suffix) or ("/" in t and t == mime) for t in tokens):
        return True
    return False if all(t.startswith(".") or "/" in t for t in tokens) else None


async def plan(
    client: MoodleClient, course_id: int, assignment_id: int, files: list[LocalFile]
) -> Plan:
    data = await client.call("mod_assign_get_assignments", **{"courseids[0]": course_id})
    found = [
        (course, item)
        for course in data.get("courses") or []
        for item in course.get("assignments") or []
        if item.get("id") == assignment_id
    ]
    if not found:
        raise ConfigurationError("this assignment is not visible to you any more")
    course, item = found[0]
    status = await client.call("mod_assign_get_submission_status", assignid=assignment_id)
    attempt = status.get("lastattempt") or {}
    submission = _submission(status)
    when = lambda v: datetime.fromtimestamp(v, UTC) if isinstance(v, int) and v else None  # noqa: E731
    extension = when(attempt.get("extensionduedate"))
    result = Plan(
        assignment_id=assignment_id,
        course=plain(course.get("fullname")),
        name=plain(item.get("name")),
        due=extension or when(item.get("duedate")),
        cutoff=when(item.get("cutoffdate")),
        drafts=bool(item.get("submissiondrafts")),
        files=files,
        current=[plain(f.get("filename")) for f in submitted_files(status)],
        status=plain(submission.get("status") or "new"),
        modified=int(submission.get("timemodified") or 0),
    )
    configs = [c for c in item.get("configs") or [] if c.get("subtype") == "assignsubmission"]
    plugins = {c.get("plugin") for c in configs}
    setting = {c.get("name"): str(c.get("value")) for c in configs if c.get("plugin") == "file"}
    now = datetime.now(UTC)
    refuse = result.problems.append
    if "file" not in plugins:
        refuse("this assignment does not take files")
    if extra := sorted(str(p) for p in plugins - ALLOWED_PLUGINS):
        refuse(f"it also asks for {', '.join(extra)}: submit it in Moodle")
    if item.get("teamsubmission"):
        refuse("group submission: submit it in Moodle")
    if item.get("timelimit") or attempt.get("timelimit"):
        refuse("timed assignment: submit it in Moodle")
    if item.get("requiresubmissionstatement"):
        refuse("you must accept a statement: submit it in Moodle")
    if not attempt.get("submissionsenabled", True) or attempt.get("locked"):
        refuse("submissions are closed or locked")
    if attempt.get("graded") or attempt.get("gradingstatus") == "graded":
        refuse("already graded")
    if not attempt.get("canedit"):
        refuse("Moodle does not let you change this submission now")
    if result.cutoff and now > result.cutoff and not extension:
        refuse("the cut-off date has passed")
    opens = when(item.get("allowsubmissionsfromdate"))
    if opens and now < opens:
        refuse("submissions are not open yet")
    if (limit := int(setting.get("maxfilesubmissions") or 0)) and len(files) > limit:
        refuse(f"at most {limit} files")
    if size := int(setting.get("maxsubmissionsizebytes") or 0):
        refuse_many = [f.name for f in files if len(f.data) > size]
        if refuse_many:
            refuse(f"over {size // 1024} KiB: {', '.join(refuse_many)}")
    for f in files:
        verdict = _accepts(setting.get("filetypeslist", ""), f.name)
        if verdict is None:
            refuse("accepted types use Moodle groups that PonkiOS cannot check: use Moodle")
            break
        if not verdict:
            refuse(f"{f.name}: type not accepted ({setting.get('filetypeslist')})")
    if result.due and now > result.due:
        result.notices.append("LATE: the due date has passed")
    if result.current:
        result.notices.append("these files will be REPLACED: " + ", ".join(result.current))
    if not result.drafts:
        result.notices.append("this assignment has no drafts: saving is the final submission")
    return result


class Journal:
    """One record per attempt, written before the first change in Moodle."""

    def __init__(self, data_dir: Path) -> None:
        self.directory = data_dir / "academic" / "submissions"

    def _path(self, assignment_id: int) -> Path:
        return self.directory / f"{assignment_id}.json"

    def blocking(self, assignment_id: int) -> dict[str, Any] | None:
        try:
            record = json.loads(self._path(assignment_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return {"outcome": "unreadable"}
        return record if record.get("outcome") in (None, Outcome.UNCERTAIN) else None

    def write(self, assignment_id: int, record: dict[str, Any]) -> None:
        write_private(self._path(assignment_id), json.dumps(record, indent=1))

    def resolve(self, assignment_id: int) -> None:
        self._path(assignment_id).unlink(missing_ok=True)


async def submit(client: MoodleWriter, current: Plan, journal: Journal) -> tuple[Outcome, str]:
    """Steps 5 to 8 of ADR-0012. Never retries a write."""
    record: dict[str, Any] = {
        "started": datetime.now(UTC).isoformat(),
        "course": current.course,
        "assignment": current.name,
        "files": {f.name: f.sha256 for f in current.files},
        "outcome": None,
    }
    journal.write(current.assignment_id, record)

    def finish(outcome: Outcome, why: str) -> tuple[Outcome, str]:
        journal.write(current.assignment_id, record | {"outcome": outcome, "detail": why})
        return outcome, why

    try:
        item_id = await client.upload(current.files)
        again = await client.call(
            "mod_assign_get_submission_status", assignid=current.assignment_id
        )
    except (MoodleError, OSError) as exc:
        if isinstance(exc, MoodleSessionError):
            return finish(Outcome.NOT_SENT, str(exc))
        # Nothing reached the submission: the draft area is private and temporary.
        return finish(Outcome.NOT_SENT, f"before saving: {exc}")
    if int(_submission(again).get("timemodified") or 0) != current.modified:
        return finish(Outcome.NOT_SENT, "the submission changed meanwhile; check it in Moodle")

    try:
        warnings = await client.call(
            "mod_assign_save_submission",
            assignmentid=current.assignment_id,
            **{"plugindata[files_filemanager]": item_id},
        )
        if current.drafts and not warnings:
            warnings = await client.call(
                "mod_assign_submit_for_grading",
                assignmentid=current.assignment_id,
                acceptsubmissionstatement=0,
            )
    except (MoodleUnavailableError, MoodleError, OSError) as exc:
        return finish(Outcome.UNCERTAIN, f"no clear answer ({exc}); check it in Moodle")
    outcome, why = await verify(client, current)
    if warnings and outcome is Outcome.UNCERTAIN:
        names = [plain(w.get("warningcode")) for w in warnings if isinstance(w, dict)]
        why += f" (Moodle: {', '.join(names)})"
    return finish(outcome, why)


async def verify(client: MoodleWriter, current: Plan) -> tuple[Outcome, str]:
    try:
        status = await client.call(
            "mod_assign_get_submission_status", assignid=current.assignment_id
        )
        submission = _submission(status)
        state = plain(submission.get("status"))
        if int(submission.get("timemodified") or 0) == current.modified:
            return Outcome.NOT_SENT, "Moodle did not save anything"
        remote = submitted_files(status)
        expected = {f.name: f for f in current.files}
        if sorted(plain(r.get("filename")) for r in remote) != sorted(expected):
            return Outcome.UNCERTAIN, "the files in Moodle are not the ones sent"
        with tempfile.TemporaryDirectory(prefix="ponki-verify-") as tmp:
            for item in remote:
                local = expected[plain(item.get("filename"))]
                target = Path(tmp) / "copy"
                await client.download(
                    str(item.get("fileurl")), target, expected_size=len(local.data)
                )
                if hashlib.sha256(target.read_bytes()).hexdigest() != local.sha256:
                    return Outcome.UNCERTAIN, f"{local.name} differs from what was sent"
    except (MoodleError, OSError, KeyError, TypeError, ValueError) as exc:
        return Outcome.UNCERTAIN, f"could not verify ({type(exc).__name__}); check it in Moodle"
    if state == "submitted":
        return Outcome.CONFIRMED, "submitted; files checked byte by byte"
    if state == "draft":
        return Outcome.DRAFT, "saved as a DRAFT: it is NOT submitted; finish it in Moodle"
    return Outcome.UNCERTAIN, f"unexpected status {state!r}; check it in Moodle"


def writer(site: str, token: SecretStr, **kwargs: Any) -> MoodleWriter:
    return MoodleWriter(site, token, **kwargs)
