"""Submit files to one Moodle assignment, once, after the owner confirms (ADR-0012).

Moodle 4.5 facts this relies on: the draft area replaces every submitted file; without drafts,
saving already submits; save and submit report refusals as warnings, not errors; the accepted
file types are not checked when saving through the web service, so they are checked here.
The submission statement is handled like the official Moodle app does: shown to the owner and
required before saving; with drafts it is sent as ``acceptsubmissionstatement``.
"""

import hashlib
import html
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

WRITE_FUNCTIONS = frozenset(
    {
        "mod_assign_save_submission",
        "mod_assign_submit_for_grading",
        "core_files_get_unused_draft_itemid",
    }
)
MAX_TEXT_CHARS = 100_000
FORMAT_HTML = 1
MAX_FILES = 20
# Plugins other than files would be emptied or left inconsistent by a files-only save.
ALLOWED_PLUGINS = frozenset({"file", "onlinetext", "comments"})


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
    has_owner_work: bool = False
    takes_files: bool = True
    text: str | None = None  # what will be in the online text; None: not used
    new_text: bool = False
    statement: str = ""  # must be accepted by the owner when not empty
    group: bool = False
    brief_digest: str = ""
    draft_problems: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)

    @property
    def problems(self) -> list[str]:
        """A local file can be valid even when writing for the whole group is forbidden."""
        if self.group:
            return [*self.draft_problems, "group submission: submit it in Moodle"]
        return self.draft_problems


def read_files(paths: list[Path]) -> list[LocalFile]:
    """Copy into memory once: what is shown, hashed and sent is the same bytes."""
    if len(paths) > MAX_FILES:
        raise ConfigurationError(f"at most {MAX_FILES} files")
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


def brief_digest(item: dict[str, Any]) -> str:
    """Compare live assignment text and file metadata without saving private URLs."""
    files = [
        [f.get(key) for key in ("filename", "filesize", "timemodified", "contenthash")]
        for f in item.get("introattachments") or []
        if isinstance(f, dict)
    ]
    data: list[Any] = [item.get("name"), item.get("intro"), files]
    intro_files = [
        [f.get(key) for key in ("filename", "filesize", "timemodified", "contenthash")]
        for f in item.get("introfiles") or []
        if isinstance(f, dict)
    ]
    if intro_files:
        data.append(intro_files)
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def group_assignment(item: dict[str, Any], attempt: dict[str, Any]) -> bool:
    return bool(item.get("teamsubmission") or attempt.get("teamsubmission"))


def _submission(status: dict[str, Any]) -> dict[str, Any]:
    attempt = status.get("lastattempt") or {}
    for key in ("submission", "teamsubmission"):
        value = attempt.get(key)
        if isinstance(value, dict) and value:
            return value
    return {}


def submitted_text(status: dict[str, Any]) -> str | None:
    for plugin in _submission(status).get("plugins") or []:
        if plugin.get("type") == "onlinetext":
            for item in plugin.get("editorfields") or []:
                if item.get("name") == "onlinetext":
                    return str(item.get("text") or "")
    return None


def to_html(text: str) -> str:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "".join(
        "<p>" + "<br>".join(html.escape(line) for line in p.splitlines()) + "</p>"
        for p in paragraphs
    )


def same_text(a: str, b: str) -> bool:
    return " ".join(plain(a).split()) == " ".join(plain(b).split())


def read_text(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise ConfigurationError(f"{path.name}: not a readable UTF-8 text file") from None
    if not text.strip() or len(text) > MAX_TEXT_CHARS:
        raise ConfigurationError(f"{path.name}: empty or longer than {MAX_TEXT_CHARS} characters")
    return text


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
    client: MoodleClient,
    course_id: int,
    assignment_id: int,
    files: list[LocalFile],
    text: str | None = None,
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
        group=group_assignment(item, attempt),
        brief_digest=brief_digest(item),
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
    result.has_owner_work = bool(
        result.current
        or result.status in ("draft", "submitted")
        or plain(submitted_text(status) or "")
    )
    configs = [c for c in item.get("configs") or [] if c.get("subtype") == "assignsubmission"]
    plugins = {c.get("plugin") for c in configs}
    setting = {c.get("name"): str(c.get("value")) for c in configs if c.get("plugin") == "file"}
    now = datetime.now(UTC)
    refuse = result.draft_problems.append
    result.takes_files = "file" in plugins
    if result.takes_files and not files:
        refuse("give the files: the ones in Moodle are replaced by exactly these")
    if not result.takes_files and files:
        refuse("this assignment does not take files")
    if "onlinetext" in plugins:
        existing = submitted_text(status) or ""
        if "pluginfile.php" in existing or "@@PLUGINFILE@@" in existing:
            refuse("its online text has embedded files: edit it in Moodle")
        result.text = to_html(text) if text is not None else existing
        result.new_text = text is not None
    elif text is not None:
        refuse("this assignment has no online text")
    if not files and not (result.text and plain(result.text)):
        refuse("nothing to submit")
    if extra := sorted(str(p) for p in plugins - ALLOWED_PLUGINS):
        refuse(f"it also asks for {', '.join(extra)}: submit it in Moodle")
    if item.get("timelimit") or attempt.get("timelimit"):
        refuse("timed assignment: submit it in Moodle")
    if item.get("requiresubmissionstatement"):
        # Same rule as the Moodle app: an empty statement is not required.
        result.statement = plain(item.get("submissionstatement"))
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
            refuse(f"over the limit of {size} bytes per file: {', '.join(refuse_many)}")
    for f in files:
        verdict = _accepts(setting.get("filetypeslist", ""), f.name)
        if verdict is None:
            refuse("accepted types use Moodle groups that PonkiOS cannot check: use Moodle")
            break
        if not verdict:
            refuse(f"{f.name}: type not accepted ({setting.get('filetypeslist')})")
    if result.due and now > result.due:
        result.notices.append("LATE: the due date has passed")
    if result.current and result.takes_files:
        result.notices.append("these files will be REPLACED: " + ", ".join(result.current))
    if result.new_text and plain(submitted_text(status) or ""):
        result.notices.append("the online text already in Moodle will be REPLACED")
    elif result.text is not None and not result.new_text and plain(result.text):
        result.notices.append("the online text already in Moodle is kept as it is")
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


async def submit(
    client: MoodleWriter, current: Plan, journal: Journal, *, accepted: bool = False
) -> tuple[Outcome, str]:
    """Steps 5 to 8 of ADR-0012. Never retries a write."""
    if current.group:
        raise ConfigurationError("group submission: submit it in Moodle")
    if current.statement and not accepted:
        raise ConfigurationError("the submission statement was not accepted")
    record: dict[str, Any] = {
        "started": datetime.now(UTC).isoformat(),
        "course": current.course,
        "assignment": current.name,
        "files": {f.name: f.sha256 for f in current.files},
        "text_sha256": hashlib.sha256((current.text or "").encode()).hexdigest(),
        "statement_accepted": accepted if current.statement else None,
        "outcome": None,
    }
    journal.write(current.assignment_id, record)

    def finish(outcome: Outcome, why: str) -> tuple[Outcome, str]:
        journal.write(current.assignment_id, record | {"outcome": outcome, "detail": why})
        return outcome, why

    plugindata: dict[str, int | str] = {}
    try:
        if current.takes_files:
            plugindata["plugindata[files_filemanager]"] = await client.upload(current.files)
        if current.text is not None:
            # An empty draft area: the text has no embedded files.
            draft = await client.call("core_files_get_unused_draft_itemid")
            plugindata |= {
                "plugindata[onlinetext_editor][text]": current.text,
                "plugindata[onlinetext_editor][format]": FORMAT_HTML,
                "plugindata[onlinetext_editor][itemid]": int(draft["itemid"]),
            }
        again = await client.call(
            "mod_assign_get_submission_status", assignid=current.assignment_id
        )
    except (MoodleError, OSError, KeyError, TypeError, ValueError) as exc:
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
            **plugindata,
        )
        if current.drafts and not warnings:
            warnings = await client.call(
                "mod_assign_submit_for_grading",
                assignmentid=current.assignment_id,
                acceptsubmissionstatement=int(accepted),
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
        if current.text is not None and not same_text(submitted_text(status) or "", current.text):
            return Outcome.UNCERTAIN, "the online text in Moodle is not the one sent"
        remote = submitted_files(status) if current.takes_files else []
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
        checked = "files checked byte by byte" if current.files else "text checked"
        return Outcome.CONFIRMED, f"submitted; {checked}"
    if state == "draft":
        return Outcome.DRAFT, "saved as a DRAFT: it is NOT submitted; finish it in Moodle"
    return Outcome.UNCERTAIN, f"unexpected status {state!r}; check it in Moodle"


def writer(site: str, token: SecretStr, **kwargs: Any) -> MoodleWriter:
    return MoodleWriter(site, token, **kwargs)


async def save_draft_only(client: MoodleWriter, current: Plan) -> tuple[bool, int, str]:
    """Save files/text into Moodle's draft state WITHOUT calling ``submit_for_grading``.

    Only permitted when ``current.drafts`` is True (otherwise saving would submit immediately).
    Returns ``(saved, new_timemodified, detail)``.
    """
    if current.group:
        return False, current.modified, "group submission: local drafts only"
    if not current.drafts:
        return False, current.modified, "assignment does not support non-final drafts"
    plugindata: dict[str, int | str] = {}
    try:
        if current.takes_files:
            plugindata["plugindata[files_filemanager]"] = await client.upload(current.files)
        if current.text is not None:
            draft = await client.call("core_files_get_unused_draft_itemid")
            plugindata |= {
                "plugindata[onlinetext_editor][text]": current.text,
                "plugindata[onlinetext_editor][format]": FORMAT_HTML,
                "plugindata[onlinetext_editor][itemid]": int(draft["itemid"]),
            }
        again = await client.call(
            "mod_assign_get_submission_status", assignid=current.assignment_id
        )
        if int(_submission(again).get("timemodified") or 0) != current.modified:
            return False, int(_submission(again).get("timemodified") or 0), "changed meanwhile"
        warnings = await client.call(
            "mod_assign_save_submission",
            assignmentid=current.assignment_id,
            **plugindata,
        )
        after = await client.call(
            "mod_assign_get_submission_status", assignid=current.assignment_id
        )
        new_mod = int(_submission(after).get("timemodified") or current.modified)
        state = plain(_submission(after).get("status"))
    except (MoodleError, OSError, KeyError, TypeError, ValueError) as exc:
        return False, current.modified, f"draft save failed: {exc}"
    if warnings:
        codes = ", ".join(plain(w.get("warningcode")) for w in warnings if isinstance(w, dict))
        return False, new_mod, f"Moodle warnings: {codes}"
    if state != "draft":
        return False, new_mod, f"unexpected draft status {state!r}"
    return True, new_mod, "saved as non-final Moodle draft"
