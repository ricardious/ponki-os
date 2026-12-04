"""Submissions against a simulated Moodle 4.5. Nothing here reaches a real site."""

import hashlib
import json
import re
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import (
    DEFAULT_SITE,
    AcademicSession,
    Course,
    SessionStore,
    Snapshot,
    SnapshotStore,
)
from ponki_worker.academic.moodle import MoodleClient
from ponki_worker.academic.submit import Journal, plan, read_files, submit, writer
from ponki_worker.academic.sync import Assignment
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError

TOKEN = "b2" * 16
NOW = int(datetime.now(UTC).timestamp())


class FakeMoodle:
    def __init__(self):
        self.calls: list[str] = []
        self.drafts = 0
        self.configs = {"enabled": "1", "maxfilesubmissions": "2", "filetypeslist": ".pdf"}
        self.extra: dict = {}
        self.attempt: dict = {}
        self.stored: list[tuple[str, bytes]] = [("viejo.pdf", b"old")]
        self.status = "draft"
        self.modified = 100
        self.draft: list[tuple[str, bytes]] = []
        self.fail: dict[str, object] = {}
        self.warn: set[str] = set()
        self.corrupt = False
        self.online = False  # the assignment has online text
        self.text = ""
        self.forms: dict[str, dict[str, str]] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "uedi.ingenieria.usac.edu.gt"
        path = request.url.path
        if path.endswith("/webservice/upload.php"):
            return self._upload(request)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if "pluginfile.php" in path:
            assert form["token"] == TOKEN
            name = path.rsplit("/", 1)[-1]
            data = dict(self.stored)[name]
            return httpx.Response(200, content=b"x" * len(data) if self.corrupt else data)
        assert form["wstoken"] == TOKEN
        name = form["wsfunction"]
        self.calls.append(name)
        self.forms[name] = form
        if name in self.fail:
            error = self.fail[name]
            if error == "network":
                raise httpx.ReadTimeout("cut")
            return httpx.Response(200, json={"errorcode": error, "message": "m"})
        return httpx.Response(200, json=getattr(self, name)(form))

    def _upload(self, request):
        self.calls.append("upload")
        if "upload" in self.fail:
            raise httpx.ConnectError("down")
        body = request.content
        assert TOKEN.encode() in body
        parts = body.split(b"--" + request.headers["content-type"].split("boundary=")[1].encode())
        self.draft = [
            (re.search(rb'filename="([^"]+)"', p)[1].decode(), p.split(b"\r\n\r\n", 1)[1][:-2])
            for p in parts
            if b'filename="' in p
        ]
        return httpx.Response(200, json=[{"filename": n, "itemid": 77} for n, _ in self.draft])

    def mod_assign_get_assignments(self, form):
        configs = [
            {"plugin": "file", "subtype": "assignsubmission", "name": k, "value": v}
            for k, v in self.configs.items()
        ] + [{"plugin": "comments", "subtype": "assignsubmission", "name": "e", "value": "1"}]
        if self.online:
            configs.append(
                {"plugin": "onlinetext", "subtype": "assignsubmission", "name": "e", "value": "1"}
            )
        item = {
            "id": 9,
            "name": "Pr-1.3",
            "duedate": NOW + 3600,
            "cutoffdate": 0,
            "submissiondrafts": self.drafts,
            "teamsubmission": 0,
            "requiresubmissionstatement": 0,
            "configs": configs,
        } | self.extra
        return {"courses": [{"fullname": "SO2", "assignments": [item]}]}

    def mod_assign_get_submission_status(self, form):
        files = [
            {"filename": n, "fileurl": f"{DEFAULT_SITE}/webservice/pluginfile.php/1/f/{n}"}
            for n, _ in self.stored
        ]
        plugin = {"type": "file", "fileareas": [{"area": "submission_files", "files": files}]}
        plugins = [plugin]
        if self.online:
            field = {"name": "onlinetext", "text": self.text, "format": 1}
            plugins.append({"type": "onlinetext", "editorfields": [field]})
        submission = {"status": self.status, "timemodified": self.modified, "plugins": plugins}
        attempt = {"submissionsenabled": True, "canedit": True, "locked": False, "graded": False}
        return {"lastattempt": attempt | self.attempt | {"submission": submission}}

    def core_files_get_unused_draft_itemid(self, form):
        return {"component": "user", "contextid": 1, "userid": 7, "filearea": "draft", "itemid": 55}

    def mod_assign_save_submission(self, form):
        if "plugindata[files_filemanager]" in form:
            assert form["plugindata[files_filemanager]"] == "77"
            self.stored = self.draft
        if "save" in self.warn:
            return [{"warningcode": "couldnotsavesubmission", "message": "m"}]
        if self.online:
            assert form["plugindata[onlinetext_editor][itemid]"] == "55"
            assert form["plugindata[onlinetext_editor][format]"] == "1"
            self.text = form["plugindata[onlinetext_editor][text]"]
        self.modified += 10
        self.status = "draft" if self.drafts else "submitted"
        return []

    def mod_assign_submit_for_grading(self, form):
        if "grade" in self.warn:
            return [{"warningcode": "couldnotsubmitforgrading", "message": "m"}]
        self.status = "submitted"
        return []


@pytest.fixture
def moodle(monkeypatch):
    monkeypatch.setattr("ponki_worker.academic.moodle.PAUSE_SECONDS", 0)
    return FakeMoodle()


@pytest.fixture
def run(moodle, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    SessionStore(tmp_path / "config").save(
        AcademicSession(site=DEFAULT_SITE, user_id=7, token=TOKEN)
    )
    SnapshotStore(tmp_path / "data").save(
        Snapshot(
            taken_at=datetime.now(UTC),
            courses=[Course(id=1, name="SO2", assignments=[Assignment(id=9, name="Pr-1.3")])],
        )
    )
    good = tmp_path / "tarea.pdf"
    good.write_bytes(b"%PDF mi tarea")

    def invoke(*args, stdin="9\n"):
        state = cli.CliState(
            transport=httpx.MockTransport(moodle.handle),
            store=CredentialStore(tmp_path / "config"),
            data_dir=tmp_path / "data",
        )
        argv = ["--api-url", "https://api.test", "academic", "submit", *map(str, args)]
        return CliRunner().invoke(cli.app, argv, obj=state, input=stdin)

    invoke.file = good
    invoke.journal = tmp_path / "data" / "academic" / "submissions" / "9.json"
    return invoke


WRITES = {"upload", "mod_assign_save_submission", "mod_assign_submit_for_grading"}


def writes(moodle):
    return [c for c in moodle.calls if c in WRITES]


def test_check_changes_nothing(run, moodle):
    result = run(9, run.file, "--check")
    assert result.exit_code == 0, result.output
    assert "REPLACED: viejo.pdf" in result.output
    assert hashlib.sha256(b"%PDF mi tarea").hexdigest()[:16] in result.output
    assert writes(moodle) == []


def test_wrong_confirmation_sends_nothing(run, moodle):
    assert run(9, run.file, stdin="si\n").exit_code == 1
    assert writes(moodle) == []
    assert not run.journal.exists()


@pytest.mark.parametrize("drafts", [0, 1])
def test_submit_and_verify_byte_by_byte(run, moodle, drafts):
    moodle.drafts = drafts
    result = run(9, run.file)
    assert "CONFIRMED" in result.output, result.output
    expected = ["upload", "mod_assign_save_submission"]
    assert writes(moodle) == expected + ["mod_assign_submit_for_grading"] * drafts
    assert moodle.stored == [("tarea.pdf", b"%PDF mi tarea")]
    assert json.loads(run.journal.read_text())["outcome"] == "CONFIRMED"
    if not drafts:
        assert "saving is the final submission" in result.output


def test_moodle_warning_means_not_sent(run, moodle):
    moodle.warn = {"save"}
    result = run(9, run.file)
    assert "NOT_SENT" in result.output
    assert run(9, run.file, "--check").exit_code == 0  # not blocked


def test_saved_but_not_submitted_is_a_draft(run, moodle):
    moodle.drafts, moodle.warn = 1, {"grade"}
    result = run(9, run.file)
    assert "DRAFT" in result.output
    assert "NOT submitted" in result.output


@pytest.mark.parametrize("step", ["mod_assign_save_submission", "mod_assign_submit_for_grading"])
def test_a_cut_answer_is_uncertain_and_blocks(run, moodle, step):
    moodle.drafts = 1
    moodle.fail[step] = "network"
    result = run(9, run.file)
    assert "UNCERTAIN" in result.output
    calls = len(moodle.calls)
    blocked = run(9, run.file)
    assert "--resolve" in blocked.output
    assert len(moodle.calls) == calls  # not even read
    assert run(9, "--resolve", stdin="y\n").exit_code == 0
    assert run(9, run.file, "--check").exit_code == 0


def test_different_bytes_in_moodle_are_uncertain(run, moodle):
    moodle.corrupt = True
    assert "UNCERTAIN" in run(9, run.file).output


def test_upload_failure_sends_nothing(run, moodle):
    moodle.fail["upload"] = "network"
    assert "NOT_SENT" in run(9, run.file).output
    assert "mod_assign_save_submission" not in moodle.calls


def test_submission_changed_meanwhile(run, moodle, monkeypatch):
    original = moodle._upload

    def upload_and_touch(request):
        moodle.modified += 1  # e.g. the owner saved something in the browser
        return original(request)

    monkeypatch.setattr(moodle, "_upload", upload_and_touch)
    assert "changed meanwhile" in run(9, run.file).output
    assert "mod_assign_save_submission" not in moodle.calls


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"extra": {"teamsubmission": 1}}, "group submission"),
        ({"extra": {"timelimit": 600}}, "timed"),
        ({"extra": {"cutoffdate": NOW - 60}}, "cut-off"),
        ({"attempt": {"canedit": False}}, "does not let you"),
        ({"attempt": {"locked": True}}, "locked"),
        ({"configs": {"enabled": "1", "filetypeslist": ".docx"}}, "type not accepted"),
        ({"configs": {"enabled": "1", "filetypeslist": "document"}}, "groups"),
        ({"configs": {"enabled": "1", "maxsubmissionsizebytes": "4"}}, "over"),
    ],
)
def test_refused_cases(run, moodle, change, message):
    for attribute, value in change.items():
        setattr(moodle, attribute, value)
    result = run(9, run.file)
    assert message in result.output
    assert "will not submit" in result.output
    assert writes(moodle) == []


STATEMENT = "<p>Declaro que este trabajo es <b>mío</b>.</p>"


def test_statement_must_be_accepted(run, moodle):
    moodle.extra = {"requiresubmissionstatement": 1, "submissionstatement": STATEMENT}
    result = run(9, run.file, stdin="no\n")
    assert "Declaro que este trabajo es mío." in result.output
    assert "statement not accepted" in result.output
    assert writes(moodle) == []
    result = run(9, run.file, stdin="accept\n9\n")
    assert "CONFIRMED" in result.output
    assert json.loads(run.journal.read_text())["statement_accepted"] is True


def test_statement_with_drafts_is_sent_as_accepted(run, moodle):
    moodle.drafts = 1
    moodle.extra = {"requiresubmissionstatement": 1, "submissionstatement": STATEMENT}
    assert "CONFIRMED" in run(9, run.file, stdin="ACCEPT\n9\n").output
    assert moodle.forms["mod_assign_submit_for_grading"]["acceptsubmissionstatement"] == "1"


def test_empty_statement_is_not_asked(run, moodle):
    moodle.extra = {"requiresubmissionstatement": 1, "submissionstatement": ""}
    result = run(9, run.file)
    assert "statement" not in result.output.lower()
    assert "CONFIRMED" in result.output


async def test_submit_refuses_without_acceptance(moodle, tmp_path):
    moodle.extra = {"requiresubmissionstatement": 1, "submissionstatement": STATEMENT}
    (tmp_path / "a.pdf").write_bytes(b"%PDF a")
    transport = httpx.MockTransport(moodle.handle)
    async with writer(DEFAULT_SITE, SecretStr(TOKEN), transport=transport) as client:
        current = await plan(client, 1, 9, read_files([tmp_path / "a.pdf"]))
        with pytest.raises(ConfigurationError, match="statement"):
            await submit(client, current, Journal(tmp_path))
    assert writes(moodle) == []


def test_online_text_is_kept_with_files(run, moodle):
    moodle.online, moodle.text = True, "<p>Enlace: repo</p>"
    result = run(9, run.file)
    assert "kept as it is" in result.output
    assert "CONFIRMED" in result.output
    assert moodle.text == "<p>Enlace: repo</p>"


def test_online_text_from_file(run, moodle, tmp_path):
    moodle.online = True
    answer = tmp_path / "respuesta.txt"
    answer.write_text("Primera línea <x>\nsegunda\n\nOtro párrafo", encoding="utf-8")
    result = run(9, run.file, "--text", answer)
    assert "CONFIRMED" in result.output
    assert moodle.text == "<p>Primera línea &lt;x&gt;<br>segunda</p><p>Otro párrafo</p>"
    original = moodle.mod_assign_save_submission

    def save_but_lose_text(form):
        result = original(form)
        moodle.text = "<p>otra cosa</p>"
        return result

    moodle.mod_assign_save_submission = save_but_lose_text
    assert "UNCERTAIN" in run(9, run.file, "--text", answer).output


def test_online_text_problems(run, moodle, tmp_path):
    answer = tmp_path / "respuesta.txt"
    answer.write_text("hola", encoding="utf-8")
    assert "no online text" in run(9, run.file, "--text", answer).output
    moodle.online = True
    moodle.text = '<img src="https://x/pluginfile.php/1/a.png">'
    assert "embedded files" in run(9, run.file).output
    assert writes(moodle) == []


def test_unknown_or_bad_files(run, moodle, tmp_path):
    assert "unknown assignment" in run(5, run.file).output
    empty = tmp_path / "vacio.pdf"
    empty.write_bytes(b"")
    assert "empty" in run(9, empty).output
    assert "regular file" in run(9, tmp_path).output
    assert moodle.calls == []


async def test_the_read_client_cannot_write():
    client = MoodleClient(DEFAULT_SITE, TOKEN)
    with pytest.raises(ValueError, match="not an allowed"):
        await client.call("mod_assign_save_submission")
    await client.__aexit__(None, None, None)
