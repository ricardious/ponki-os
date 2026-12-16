import base64
import hashlib
import json
import re
import stat
import time
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import academic, cli
from ponki_worker.academic.moodle import READ_FUNCTIONS, MoodleClient, MoodleError
from ponki_worker.academic.sync import Course, Material, SnapshotStore, material_path, plain
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError

SITE = academic.DEFAULT_SITE
TOKEN = "a1" * 16
FILE = f"{SITE}/webservice/pluginfile.php/9/mod_resource/content/1/a.pdf?forcedownload=1"


class FakeMoodle:
    """Answers with the shapes declared in Moodle 4.5's external functions."""

    def __init__(self):
        self.calls = []
        self.errors = {}
        self.status = "new"
        self.duedate = 4_000_000_000
        self.grade = "-"
        self.file = b"%PDF"
        self.events = []

    def handle(self, request):
        assert TOKEN not in str(request.url)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if "pluginfile" in request.url.path:
            assert form == {"token": TOKEN}
            return httpx.Response(200, content=self.file)
        assert form["wstoken"] == TOKEN
        name = form["wsfunction"]
        self.calls.append(name)
        if name in self.errors:
            error = self.errors[name]
            if isinstance(error, int):
                return httpx.Response(error, headers={"location": "https://evil.test/"})
            return httpx.Response(200, json={"errorcode": error, "message": f"secret {TOKEN}"})
        if name == "core_calendar_get_action_events_by_timesort":
            ids = [e["id"] for e in self.events]
            start = ids.index(int(form["aftereventid"])) + 1 if form["aftereventid"] != "0" else 0
            return httpx.Response(
                200, json={"events": self.events[start : start + int(form["limitnum"])]}
            )
        return httpx.Response(200, json=self.replies()[name])

    def replies(self):
        content = {"type": "file", "filepath": "/", "filesize": 4, "timemodified": 1000}
        return {
            "core_webservice_get_site_info": {"userid": 7},
            "core_enrol_get_users_courses": [
                {"id": 1, "fullname": "Redes [red]1[/red]", "enddate": 0},
                {"id": 2, "fullname": "Viejo", "enddate": 1000},
            ],
            "core_course_get_contents": [
                {
                    "modules": [
                        {"id": 5, "name": "Foro"},
                        {
                            "id": 6,
                            "name": "Guía",
                            "contents": [
                                content | {"filename": "a.pdf", "fileurl": FILE},
                                content | {"filename": "x", "fileurl": "https://evil.test/x"},
                                {"type": "url", "filename": "y", "fileurl": "https://y.test"},
                            ],
                        },
                    ]
                }
            ],
            "mod_assign_get_assignments": {
                "courses": [
                    {
                        "assignments": [
                            {
                                "id": 3,
                                "name": "Tarea 1",
                                "intro": "<p>Haz <b>esto</b></p><script>x()</script>",
                                "duedate": self.duedate,
                                "cutoffdate": 0,
                            }
                        ]
                    }
                ]
            },
            "mod_assign_get_submission_status": {
                "lastattempt": {"submission": {"status": self.status}}
            },
            "gradereport_user_get_grade_items": {
                "usergrades": [{"userid": uid, "gradeitems": [self.item(uid)]} for uid in (7, 8)]
            },
        }

    def item(self, uid):
        return {
            "id": uid,
            "itemname": None,
            "itemtype": "course",
            "gradeformatted": self.grade,
            "grademax": 100,
        }


@pytest.fixture
def moodle(monkeypatch):
    monkeypatch.setattr("ponki_worker.academic.moodle.PAUSE_SECONDS", 0)
    return FakeMoodle()


@pytest.fixture
def invoke(moodle, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    monkeypatch.setattr(cli, "new_passport", lambda: "pass")

    def run(*args, stdin=None):
        state = cli.CliState(
            transport=httpx.MockTransport(moodle.handle),
            store=CredentialStore(tmp_path / "config"),
            data_dir=tmp_path / "data",
        )
        argv = ["--api-url", "https://api.test", "academic", *args]
        return CliRunner().invoke(cli.app, argv, obj=state, input=stdin)

    return run


def launch_link(site=SITE, passport="pass", token=TOKEN):
    signature = hashlib.md5(f"{site}{passport}".encode(), usedforsecurity=False).hexdigest()
    raw = f"{signature}:::{token}:::{'p' * 64}".encode()
    return "moodlemobile://token=" + base64.b64encode(raw).decode()


@pytest.fixture
def logged_in(invoke):
    result = invoke("login", stdin=launch_link() + "\n")
    assert result.exit_code == 0, result.output
    return result


def client(moodle):
    transport = httpx.MockTransport(moodle.handle)
    return MoodleClient(SITE, SecretStr(TOKEN), transport=transport, pause=0)


def test_login_keeps_only_the_token_in_a_private_file(logged_in, tmp_path):
    path = tmp_path / "config" / "academic" / "session.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {"site": SITE, "user_id": 7, "token": TOKEN}
    assert TOKEN not in logged_in.output
    assert "launch.php?service=moodle_mobile_app&passport=pass&confirmed=1" in logged_in.output


@pytest.mark.parametrize(
    "link",
    [
        "",
        "https://example.test",
        "moodlemobile://token=%%%",
        launch_link(passport="other"),
        launch_link(site="https://evil.test"),
        launch_link(token="short"),
    ],
)
def test_foreign_or_broken_links_are_refused(link):
    with pytest.raises(ConfigurationError) as error:
        academic.parse_launch_link(link, site=SITE, passport="pass")
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize("variant", [lambda v: v + "/", lambda v: v.replace("=", "%3D"), str])
def test_browser_variants_of_the_link(variant):
    scheme, _, rest = launch_link().partition("token=")
    link = f"{scheme}token={variant(rest)}"
    token = academic.parse_launch_link(link, site=SITE, passport="pass")
    assert token.get_secret_value() == TOKEN


async def test_only_read_functions_can_be_called(moodle):
    async with client(moodle) as c:
        with pytest.raises(ValueError, match="not an allowed"):
            await c.call("mod_assign_save_submission")
    assert moodle.calls == []
    assert not [f for f in READ_FUNCTIONS if not re.search(r"_get_", f)]


def test_sync_then_detect_changes(invoke, logged_in, moodle, tmp_path):
    first = invoke("sync")
    assert first.exit_code == 0, first.output
    assert "1 courses, 1 assignments, 1 files listed" in first.output
    assert "•" not in first.output
    saved = tmp_path / "data" / "academic" / "snapshot.json"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    course, finished = json.loads(saved.read_text())["courses"]
    assert finished["enddate"]
    assert not finished["assignments"]
    assert course["assignments"][0]["description"] == "Haz esto"
    assert [g["id"] for g in course["grades"]] == [7]  # nobody else's grades
    assert TOKEN not in saved.read_text()

    moodle.status, moodle.grade, moodle.duedate = "submitted", "90.00", 4_000_000_100
    second = invoke("sync").output
    for expected in ("due date changed", "is now submitted", "grade updated"):
        assert expected in second
    assert "•" not in invoke("sync").output

    assert "Tarea 1" not in invoke("tasks").output
    assert "Tarea 1" in invoke("tasks", "--all").output
    assert "90.00" in invoke("grades", "1").output
    assert "Redes [red]1[/red]" in invoke("courses").output


def test_a_refused_part_keeps_previous_data(invoke, logged_in, moodle):
    moodle.grade = "80"
    invoke("sync")
    moodle.errors["gradereport_user_get_grade_items"] = "nopermission"
    result = invoke("sync")
    assert result.exit_code == 0
    assert "nopermission" in result.output
    assert TOKEN not in result.output
    assert "grade updated" not in result.output
    assert "80" in invoke("grades", "1").output


@pytest.mark.parametrize(
    ("error", "message"), [("invalidtoken", "log"), (503, "HTTP 503"), (302, "HTTP 302")]
)
def test_failures_stop_without_touching_the_snapshot(
    invoke, logged_in, moodle, tmp_path, error, message
):
    invoke("sync")
    path = tmp_path / "data" / "academic" / "snapshot.json"
    before = path.read_bytes()
    moodle.errors["core_enrol_get_users_courses"] = error
    result = invoke("sync")
    assert result.exit_code == 1
    assert message in result.output
    assert path.read_bytes() == before


def test_finished_courses_only_on_request(invoke, logged_in, tmp_path):
    assert "2 courses" in invoke("sync", "--all").output
    assert "1 courses" in invoke("sync").output  # archived but still on disk
    store = SnapshotStore(tmp_path / "data")
    current, finished = store.load_all().courses
    store.set_visible(current, False)
    store.set_visible(finished, True)
    assert invoke("sync").exit_code == 0
    assert [c.id for c in store.load().courses] == [2]
    assert invoke("sync", "--all").exit_code == 0
    assert [c.id for c in store.load().courses] == [2]
    assert store.load_all().courses[0].assignments


def test_download_is_incremental_and_checks_size(invoke, logged_in, moodle, tmp_path):
    invoke("sync")
    moodle.file = json.dumps({"errorcode": "nopermission"}).encode()
    failed = invoke("download", "1")
    assert failed.exit_code == 1
    assert "nopermission" in failed.output
    moodle.file = b"%P"
    assert "incomplete" in invoke("download", "1").output
    root = tmp_path / "data" / "academic" / "materials"
    assert not [p for p in root.rglob("*") if p.is_file()]
    moodle.file = b"%PDF"
    assert "1 downloaded" in invoke("download", "1").output
    assert "0 downloaded, 1 up to date" in invoke("download", "1").output
    (saved,) = [p for p in root.rglob("*") if p.is_file()]
    assert (saved.name, stat.S_IMODE(saved.stat().st_mode)) == ("a.pdf", 0o600)


async def test_token_is_never_sent_to_other_hosts(moodle, tmp_path):
    async with client(moodle) as c:
        for url in ("https://evil.test/x", f"{SITE}/webservice/pluginfile.php.evil", f"{SITE}@e"):
            with pytest.raises(MoodleError, match="not hosted"):
                await c.download(url, tmp_path / "x", expected_size=0)


@pytest.mark.parametrize(
    "path", ["../../../etc/passwd", "a/../../b", "..", "/x", "é" * 300 + ".pdf"]
)
def test_remote_names_cannot_escape(path):
    root = Path("/root-dir")
    course = Course(id=1, name="../..")
    material = Material(module_id=2, module="/..", path=path, size=0, modified=0, url="")
    target = material_path(root, course, material)
    assert target.is_relative_to(root)
    assert ".." not in target.parts
    assert all(len(p.encode()) <= 200 for p in target.parts)


def test_overdue_tasks_stay_visible_while_moodle_may_accept_them(invoke, logged_in, moodle):
    moodle.duedate = int(time.time()) - 86400
    invoke("sync")
    assert "Tarea 1" in invoke("tasks").output
    moodle.duedate -= 40 * 86400
    invoke("sync")
    assert "Tarea 1" not in invoke("tasks").output


def test_old_tasks_are_not_asked_again(invoke, logged_in, moodle):
    moodle.duedate = int(time.time()) - 90 * 86400
    assert "1/2 Redes [red]1[/red]" in invoke("sync").output
    invoke("sync")
    assert moodle.calls.count("mod_assign_get_submission_status") == 1
    invoke("sync", "--all")
    assert moodle.calls.count("mod_assign_get_submission_status") > 1


def event(number, module="quiz", when=4_000_000_000):
    course = {"fullname": "Redes"}
    name = f"Corto {number}"
    return {"id": number, "name": name, "modulename": module, "timesort": when, "course": course}


def test_dashboard_timeline(invoke, logged_in, moodle):
    moodle.events = [event(n) for n in range(1, 121)]
    assert "•" not in invoke("sync").output
    output = invoke("upcoming").output
    assert output.count("quiz") == 120  # every page was read
    moodle.events = [event(1, when=4_000_000_500), event(500), event(501, "assign")]
    changed = invoke("sync").output
    assert "Redes: date changed for Corto 1\n" in changed
    assert "Redes: new on the dashboard: Corto 500" in changed
    assert "Corto 501" not in changed
    moodle.errors["core_calendar_get_action_events_by_timesort"] = "nopermission"
    assert "dashboard timeline" in invoke("sync").output
    assert "Corto 500" in invoke("upcoming").output


def test_snapshot_from_before_the_timeline(invoke, logged_in, moodle, tmp_path):
    invoke("sync")
    path = tmp_path / "data" / "academic" / "snapshot.json"
    data = json.loads(path.read_text())
    del data["events"]
    path.write_text(json.dumps(data))
    assert "was not read yet" in invoke("upcoming").output
    moodle.events = [event(1)]
    assert "•" not in invoke("sync").output


def test_logout_and_purge(invoke, logged_in, tmp_path):
    invoke("sync")
    assert invoke("purge", stdin="n\n").exit_code == 1
    assert (tmp_path / "data" / "academic").exists()
    assert invoke("purge", stdin="y\n").exit_code == 0
    assert not (tmp_path / "data" / "academic").exists()
    invoke("logout")
    assert "ponki academic login" in invoke("sync").output


def test_session_readable_by_others_is_refused(invoke, logged_in, tmp_path):
    (tmp_path / "config" / "academic" / "session.json").chmod(0o644)
    assert "accessible by other users" in invoke("sync").output


def test_plain_text_drops_markup_and_controls():
    assert plain("<p>a\x1b[2J</p><style>b</style><p>&lt;c&gt;") == "a[2J\n<c>"
