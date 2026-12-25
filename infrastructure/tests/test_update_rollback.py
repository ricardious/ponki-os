"""./install.sh --update against real Git repositories, with fake uv and systemctl (ADR-0032)."""

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SYSTEMCTL = """#!/bin/bash
shift
case "$1" in
  list-units)
    # The unit patterns are the last arguments; "on" and "busy" hold what is running.
    for pattern in "$@"; do
      while read -r unit; do [[ "$unit" == $pattern ]] && echo "$unit loaded active"; done \\
        < <(cat "$HOME/on" "$HOME/busy" 2>/dev/null)
    done; exit 0;;
  is-active)
    unit="${@: -1}"; version="$(cat "$HOME/repo/version")"
    grep -qx "$unit" "$HOME/on" && [[ ! -e "$HOME/breaks-$version" ]];;
  stop) shift; echo "stop $*" >> "$HOME/log"
    for unit in "$@"; do sed -i "/^$unit$/d" "$HOME/on"; done;;
  start) shift; echo "start $*" >> "$HOME/log"; printf '%s\\n' "$@" >> "$HOME/on";;
esac
"""
UV = """#!/bin/bash
[[ "$1" == sync ]] || exit 0
version="$(cat version)"
echo "sync $version" >> "$HOME/log"
[[ ! -e "$HOME/no-sync-$version" ]]
"""
BOT, WORKER, TIMER = (
    "ponki-telegram-bot.service",
    "ponki-worker.service",
    "ponki-academic-sync.timer",
)


@dataclass
class Pc:
    home: Path

    @property
    def repo(self) -> Path:
        return self.home / "repo"

    def git(self, *args: str, cwd: Path | None = None) -> str:
        done = subprocess.run(  # noqa: S603
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: S607
            cwd=cwd or self.repo,
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def release(self, version: str) -> None:
        upstream = self.home / "upstream"
        (upstream / "version").write_text(version)
        self.git("add", "-A", cwd=upstream)
        self.git("commit", "-qm", version, cwd=upstream)

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            [str(self.repo / "install.sh"), *args],
            env={
                "HOME": str(self.home),
                "PATH": f"{self.home / 'bin'}:/usr/bin:/bin",
                "PONKI_UPDATE_SETTLE_SECONDS": "0",
            },
            capture_output=True,
            text=True,
        )

    def version(self) -> str:
        return (self.repo / "version").read_text()

    def running(self) -> set[str]:
        return set((self.home / "on").read_text().split())

    def log(self) -> list[str]:
        path = self.home / "log"
        return path.read_text().splitlines() if path.exists() else []


@pytest.fixture
def pc(tmp_path: Path) -> Pc:
    pc = Pc(tmp_path)
    upstream = tmp_path / "upstream"
    (upstream / "infrastructure").mkdir(parents=True)
    for part in ("scripts", "systemd"):
        shutil.copytree(REPO_ROOT / "infrastructure" / part, upstream / "infrastructure" / part)
    shutil.copy2(REPO_ROOT / "install.sh", upstream / "install.sh")
    pc.git("init", "-qb", "main", cwd=upstream)
    pc.release("one")
    pc.git("clone", "-q", str(upstream), str(pc.repo), cwd=tmp_path)
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, body in {"systemctl": SYSTEMCTL, "uv": UV}.items():
        (tools / name).write_text(body)
        (tools / name).chmod(0o700)
    (tmp_path / "on").write_text(f"{BOT}\n{WORKER}\n{TIMER}\n")
    return pc


def test_update_then_rollback_then_update_again(pc: Pc) -> None:
    pc.release("two")
    done = pc.run("--update")
    assert done.returncode == 0, done.stderr
    assert "--rollback" in done.stdout
    assert pc.version() == "two"
    assert pc.running() == {BOT, WORKER, TIMER}

    back = pc.run("--rollback")
    assert back.returncode == 0, back.stderr
    assert (pc.version(), pc.running()) == ("one", {BOT, WORKER, TIMER})
    assert pc.log()[-2] == "sync one"
    assert "Ya usas la versión anterior" in pc.run("--rollback").stdout

    assert pc.run("--update").returncode == 0
    assert pc.version() == "two"


@pytest.mark.parametrize("fault", ["no-sync-two", "breaks-two"])
def test_a_broken_version_is_undone(pc: Pc, fault: str) -> None:
    (pc.home / fault).touch()
    pc.release("two")
    done = pc.run("--update")
    assert done.returncode == 1
    assert "funciona con la versión anterior" in done.stderr
    assert (pc.version(), pc.running()) == ("one", {BOT, WORKER, TIMER})
    assert pc.git("status", "--porcelain") == ""


def test_a_failed_pull_leaves_everything_running(pc: Pc) -> None:
    pc.release("two")
    (pc.repo / "version").write_text("edited by hand")
    done = pc.run("--update")
    assert done.returncode == 1
    assert (pc.version(), pc.running()) == ("edited by hand", {BOT, WORKER, TIMER})


def test_local_edits_survive_a_rollback(pc: Pc) -> None:
    pc.release("two")
    assert pc.run("--update").returncode == 0
    (pc.repo / "version").write_text("edited by hand")
    done = pc.run("--rollback")
    assert done.returncode == 1
    assert (pc.version(), pc.running()) == ("edited by hand", {BOT, WORKER, TIMER})


def test_update_waits_for_running_jobs(pc: Pc) -> None:
    pc.release("two")
    (pc.home / "busy").write_text("ponki-academic-quizzes.service\n")
    done = pc.run("--update")
    assert done.returncode == 1
    assert "ponki-academic-quizzes.service" in done.stderr
    assert (pc.version(), pc.log()) == ("one", [])


def test_rollback_needs_a_previous_version(pc: Pc) -> None:
    done = pc.run("--rollback")
    assert done.returncode == 1
    assert "No hay una versión anterior" in done.stderr
    assert pc.run("--rollback", "--update").returncode == 1


# ---------------------------------------------------------------- failure notice

TOKEN = "123456:test-only_token"


def _fail(home: Path, unit: str = WORKER, result: str = "exit-code") -> None:
    done = subprocess.run(  # noqa: S603
        [str(REPO_ROOT / "infrastructure/scripts/notify-failure.sh"), unit],
        env={
            "HOME": str(home),
            "PATH": f"{home / 'bin'}:/usr/bin:/bin",
            "SERVICE_RESULT": result,
            "EXIT_STATUS": "203",
        },
        capture_output=True,
        text=True,
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.fixture
def notified(tmp_path: Path) -> Path:
    config = tmp_path / ".config/ponki"
    config.mkdir(parents=True)
    (config / "telegram.token").write_text(TOKEN + "\n")
    (config / "telegram.json").write_text('{"chat_id": 42}\n')
    curl = tmp_path / "bin/curl"
    curl.parent.mkdir()
    curl.write_text(
        '#!/bin/bash\ncat >> "$HOME/stdin"\n'
        'echo "CALL $*" >> "$HOME/args"\n[[ ! -e "$HOME/off" ]]\n'
    )
    curl.chmod(0o700)
    return tmp_path


def test_failure_is_reported_once_without_exposing_the_token(notified: Path) -> None:
    _fail(notified)
    _fail(notified)
    args = (notified / "args").read_text()
    assert args.count("CALL") == 1
    assert "los trabajos de la PC" in args
    assert "exit-code, código 203" in args
    assert "chat_id=42" in args
    assert TOKEN not in args
    assert TOKEN in (notified / "stdin").read_text()
    _fail(notified, BOT)  # each service has its own limit
    assert (notified / "args").read_text().count("CALL") == 2


def test_an_unsent_notice_is_tried_again(notified: Path) -> None:
    (notified / "off").touch()
    _fail(notified)
    (notified / "off").unlink()
    _fail(notified)
    assert (notified / "args").read_text().count("CALL") == 2


def test_nothing_is_sent_for_a_clean_stop_or_a_strange_setup(notified: Path) -> None:
    _fail(notified, result="success")
    _fail(notified, unit="../../etc/passwd")
    (notified / ".config/ponki/telegram.token").write_text('1:a"\nurl = "https://evil.example')
    _fail(notified)
    assert not (notified / "args").exists()


def test_every_service_reports_its_failures() -> None:
    for unit in (REPO_ROOT / "infrastructure/systemd").glob("*.service"):
        assert "ExecStopPost=-@REPO@/infrastructure/scripts/notify-failure.sh %n" in (
            unit.read_text().splitlines()
        ), unit.name
    assert os.access(REPO_ROOT / "infrastructure/scripts/notify-failure.sh", os.X_OK)
