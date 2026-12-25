"""Verification tests for the interactive root ./install.sh script."""

import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = REPO_ROOT / "install.sh"


def test_install_script_syntax_and_executable() -> None:
    assert INSTALL_SCRIPT.is_file()
    assert os.access(INSTALL_SCRIPT, os.X_OK)
    res = subprocess.run(["bash", "-n", str(INSTALL_SCRIPT)], capture_output=True, text=True)  # noqa: S603, S607
    assert res.returncode == 0, res.stderr


def test_install_script_help_and_https_guard() -> None:
    help_res = subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--help"], capture_output=True, text=True
    )
    assert help_res.returncode == 0
    assert "--update" in help_res.stdout
    assert "--check" in help_res.stdout

    bad_url = subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--api-url", "http://example.com", "--check"],
        capture_output=True,
        text=True,
    )
    assert bad_url.returncode != 0
    assert "https://" in bad_url.stderr


def test_install_script_check_mode_is_read_only(tmp_path: Path) -> None:
    env = {**os.environ, "XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    res = subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--check"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 0, res.stderr
    assert "Comprobación de entorno" in res.stdout
    assert not (tmp_path / "cfg").exists()


def test_install_script_supports_multiple_package_managers(tmp_path: Path) -> None:
    for mgr in ("dnf", "apt-get", "pacman", "zypper", "brew"):
        env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(tmp_path / f"cfg-{mgr}"),
            "PONKI_PKG_MANAGER": mgr,
        }
        res = subprocess.run(  # noqa: S603
            [str(INSTALL_SCRIPT), "--check"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert res.returncode == 0, f"{mgr}: {res.stderr}"
        assert f"gestor: {mgr}" in res.stdout


def _run_atlas(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    tools = home / "bin"
    tools.mkdir(parents=True, exist_ok=True)
    git = tools / "git"
    git.write_text(
        """#!/bin/bash
set -eu
if [[ $1 == clone ]]; then
    [[ $3 == https://github.com/ricardious/ponki-atlas.git ]]
    mkdir -p "$4/.git" "$4/.obsidian/plugins/ponki-atlas" "$4/.obsidian/themes/Ponki Atlas"
    echo "$3" > "$4/.git/origin"
    touch "$4/.obsidian/plugins/ponki-atlas/main.js" "$4/.obsidian/themes/Ponki Atlas/theme.css"
elif [[ $1 == -C ]]; then
    cat "$2/.git/origin"
else
    exit 1
fi
"""
    )
    uv = tools / "uv"
    uv.write_text(
        """#!/bin/bash
set -eu
[[ "$1 $2 $3 $4 $5 $6" == "run --locked ponki notes configure --vault" ]]
mkdir -p "$PONKI_CONFIG_DIR"
echo "$7" > "$PONKI_CONFIG_DIR/notes.json"
"""
    )
    for tool in (git, uv):
        tool.chmod(0o700)
    env = {
        "HOME": str(home),
        "PATH": f"{tools}:/usr/bin:/bin",
        "PONKI_CONFIG_DIR": str(home / "custom"),
    }
    return subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--atlas", *args], capture_output=True, text=True, env=env
    )


def test_atlas_install_seeds_layout_once(tmp_path: Path) -> None:
    home = tmp_path / "test home"
    vault = home / "ponki-atlas"
    result = _run_atlas(home)
    assert result.returncode == 0, result.stderr
    notes = home / "custom/notes.json"
    assert notes.read_text().strip() == str(vault)
    layout = vault / ".obsidian/workspace.json"
    plugins = vault / ".obsidian/core-plugins.json"
    assert json.loads(plugins.read_text()) == dict.fromkeys(
        ["daily-notes", "templates", "bases"], True
    )
    workspace = json.loads(layout.read_text())
    for side, name in [
        ("main", "ponki-atlas"),
        ("left", "ponki-atlas-navigation"),
        ("right", "ponki-atlas-focus"),
    ]:
        tabs = workspace[side]["children"][0]
        assert tabs["children"][tabs["currentTab"]]["state"]["type"] == name

    for path in (notes, layout, plugins):
        path.write_text("personal")
    result = _run_atlas(home)
    assert result.returncode == 0, result.stderr
    assert all(path.read_text() == "personal" for path in (notes, layout, plugins))


def test_atlas_refuses_occupied_path_or_combined_modes(tmp_path: Path) -> None:
    vault = tmp_path / "ponki-atlas"
    assert _run_atlas(tmp_path, "--check").returncode != 0
    assert not vault.exists()
    vault.mkdir()
    assert _run_atlas(tmp_path).returncode != 0
    assert not list(vault.iterdir())
    assert not (tmp_path / "custom/notes.json").exists()


def test_agy_setup_uses_dedicated_login_without_registering_worker(tmp_path: Path) -> None:
    for name, command in {
        "uname": "echo Linux",
        "agy": "exit 1",
        "uv": 'echo "$*" >> "$HOME/calls"',
    }.items():
        tool = tmp_path / name
        tool.write_text(f"#!/bin/bash\n{command}\n")
        tool.chmod(0o700)

    env = {"HOME": str(tmp_path), "PATH": f"{tmp_path}:/usr/bin:/bin"}
    result = subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--agy"], capture_output=True, text=True, env=env
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "calls").read_text().splitlines() == [
        "run --locked ponki agent login antigravity",
        "run --locked ponki agent status",
    ]


def test_update_preserves_registered_api_without_reading_token(tmp_path: Path) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, command in {
        "git": 'test "$*" = "pull --ff-only"',
        "systemctl": 'test "$2" != is-active',
        "uv": 'echo "$PONKI_API_URL $*" >> "$HOME/calls"',
    }.items():
        tool = tools / name
        tool.write_text(f"#!/bin/bash\n{command}\n")
        tool.chmod(0o700)
    config = tmp_path / ".config/ponki"
    config.mkdir(parents=True)
    worker = config / "worker.json"
    worker.write_text('{"api_url":"https://custom.example","token":"test-marker"}')
    env = {"HOME": str(tmp_path), "PATH": f"{tools}:/usr/bin:/bin"}

    for flags, expected in [
        ([], ""),
        (["--api-url", "https://explicit.example"], "https://explicit.example"),
    ]:
        result = subprocess.run(  # noqa: S603
            [str(INSTALL_SCRIPT), "--update", *flags], capture_output=True, text=True, env=env
        )
        assert result.returncode == 0, result.stderr
        assert "test-marker" not in result.stdout + result.stderr
        assert (tmp_path / "calls").read_text().splitlines()[
            -1
        ] == f"{expected} run --no-sync ponki doctor"
        for service in ("worker", "telegram-bot", "dashboard-bridge"):
            unit = tmp_path / f".config/systemd/user/ponki-{service}.service"
            assert f"Environment=PONKI_API_URL={expected}" in unit.read_text().splitlines()
            assert "test-marker" not in unit.read_text()

    # During the first update, the old installer calls the new unit script
    # with the previous project's default URL even for a custom instance.
    result = subprocess.run(  # noqa: S603
        [
            str(REPO_ROOT / "infrastructure/scripts/install-user-units.sh"),
            "https://ponki-api.vercel.app",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    worker_unit = tmp_path / ".config/systemd/user/ponki-worker.service"
    assert "Environment=PONKI_API_URL=" in worker_unit.read_text().splitlines()


def test_telegram_admin_is_standalone(tmp_path: Path) -> None:
    script = tmp_path / "install.sh"
    script.write_bytes(INSTALL_SCRIPT.read_bytes())
    script.chmod(0o700)
    cli = tmp_path / ".venv/bin/ponki"
    cli.parent.mkdir(parents=True)
    cli.write_text('#!/bin/bash\n[[ "$*" == "bot configure-admin" ]] || exit 1\necho configured\n')
    cli.chmod(0o700)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    for args, expected in [([], True), (["--update"], False), (["--check"], False)]:
        result = subprocess.run(  # noqa: S603
            [str(script), "--telegram-admin", *args],
            input="n\n",
            capture_output=True,
            text=True,
            env=env,
        )
        assert (result.returncode == 0) == expected
        assert ("configured" in result.stdout) == expected


def test_update_preserves_only_project_playwright(tmp_path: Path) -> None:
    script = tmp_path / "install.sh"
    script.write_bytes(INSTALL_SCRIPT.read_bytes())
    script.chmod(0o700)
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, command in {
        "systemctl": "exit 1",
        "git": '[[ "$*" == "pull --ff-only" ]]',
        "uv": 'echo "$*" >> "$HOME/calls"',
        "playwright": "exit 1",  # Global CLI must not opt this project in.
    }.items():
        tool = tools / name
        tool.write_text(f"#!/bin/bash\n{command}\n")
        tool.chmod(0o700)

    def update(*args: str, environment: str = "") -> list[str]:
        env = {"HOME": str(tmp_path), "PATH": f"{tools}:/usr/bin:/bin"}
        if environment:
            env["UV_PROJECT_ENVIRONMENT"] = environment
        calls = tmp_path / "calls"
        calls.write_text("")
        result = subprocess.run(  # noqa: S603
            [str(script), "--update", *args], env=env, capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        return calls.read_text().splitlines()

    sync = "sync --locked --all-packages"
    doctor = "run --no-sync ponki doctor"
    browser = [f"{sync} --extra browser", "run --no-sync playwright install chromium", doctor]
    assert update() == [sync, doctor]
    assert update("--with-browser") == browser
    local = tmp_path / ".venv/bin/playwright"
    local.parent.mkdir(parents=True)
    local.touch(mode=0o700)
    assert update() == browser
    assert update("--with-browser") == browser
    assert update(environment="custom env") == [sync, doctor]
    local.parent.parent.rename(tmp_path / "custom env")
    assert update(environment="custom env") == browser


def _agent_tools(home: Path) -> None:
    for name in ("codex", "agy", "opencode", "systemctl"):
        tool = home / name
        tool.write_text("""#!/bin/bash
name=${0##*/}
case "$1" in
 --version) if [[ -f "$HOME/$name.done" ]]; then echo v2.0.0; else echo v1.0.0; fi;;
 --help) echo "  update   Update"; echo "  upgrade, update    Upgrade";;
 --user)
   if [[ "$2" == list-units ]]; then
     if [[ "$*" == *ponki-academic-sync.service* ]]; then
       if [[ -e "$HOME/busy" ]]; then echo ponki-academic-sync.service; fi
     else
       echo ponki-worker.service
       echo ponki-academic-quizzes.timer
     fi
   else
     echo "$*" >> "$HOME/services"
   fi;;
 *) echo "$name $*" >> "$HOME/calls"
    [[ ! -e "$HOME/$name.fail" ]] || exit 1
    touch "$HOME/$name.done";;
esac
""")
        tool.chmod(0o700)


def _update_agents(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--update-agents", *args],
        env={"HOME": str(home), "PATH": f"{home}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )


def test_agent_update_versions_and_partial_failure(tmp_path: Path) -> None:
    _agent_tools(tmp_path)
    (tmp_path / "codex.fail").touch()
    result = _update_agents(tmp_path)
    assert result.returncode == 1
    assert "1.0.0 → 2.0.0" in result.stdout
    assert "Error al actualizar codex" in result.stderr
    assert (tmp_path / "calls").read_text().splitlines() == [
        "agy update",
        "codex update",
        "opencode upgrade",
    ]
    assert (tmp_path / "services").read_text().splitlines() == [
        "--user stop ponki-academic-quizzes.timer ponki-worker.service",
        "--user start ponki-academic-quizzes.timer ponki-worker.service",
    ]


def test_agent_update_scope_and_busy_checks(tmp_path: Path) -> None:
    import fcntl

    _agent_tools(tmp_path)
    assert _update_agents(tmp_path, "--update").returncode != 0
    assert _update_agents(tmp_path, "unknown").returncode != 0
    (tmp_path / "busy").touch()
    assert _update_agents(tmp_path, "agy").returncode != 0
    (tmp_path / "busy").unlink()
    profile = tmp_path / ".config/ponki/agents/antigravity/.gemini/antigravity-cli"
    profile.mkdir(parents=True)
    with (profile / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert _update_agents(tmp_path, "agy").returncode != 0
    assert not (tmp_path / "calls").exists()
    assert not (tmp_path / "services").exists()
    result = _update_agents(tmp_path, "antigravity")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "calls").read_text() == "agy update\n"


def test_agent_update_uses_matching_global_npm_only(tmp_path: Path) -> None:
    _agent_tools(tmp_path)
    entry = tmp_path / "node_modules/@openai/codex/bin/codex.js"
    entry.parent.mkdir(parents=True)
    (tmp_path / "codex").rename(entry)
    (tmp_path / "codex").symlink_to(entry)
    npm = tmp_path / "npm"
    npm.write_text("""#!/bin/bash
if [[ "$1" == root ]]; then
    echo "$HOME/node_modules"
else
    echo "$*" >> "$HOME/calls"
fi
""")
    npm.chmod(0o700)
    result = _update_agents(tmp_path, "codex")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "calls").read_text() == "install -g @openai/codex@latest\n"


def _run_meet(home: Path, source: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ | {
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": str(home / "gitconfig"),
        "GIT_ALLOW_PROTOCOL": "file",
    }
    (home / "gitconfig").write_text(
        f'[url "file://{source}"]\n\tinsteadOf = https://github.com/ricardious/ponki-meet.git\n'
        "[user]\n\tname = t\n\temail = t@example.test\n"
    )
    return subprocess.run(  # noqa: S603
        [str(INSTALL_SCRIPT), "--meet"], capture_output=True, text=True, env=env, check=False
    )


def _commit(repo: Path, text: str) -> None:
    (repo / "extension").mkdir(parents=True, exist_ok=True)
    (repo / "extension/manifest.json").write_text(text)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", text]):
        subprocess.run([*git, *args], check=True)  # noqa: S603


def test_meet_extension_is_cloned_then_updated(tmp_path: Path) -> None:
    home, source = tmp_path / "home", tmp_path / "source"
    home.mkdir()
    _commit(source, "one")
    first = _run_meet(home, source)
    assert first.returncode == 0, first.stderr
    manifest = home / "ponki-meet/extension/manifest.json"
    assert manifest.read_text() == "one"
    assert "al día" in _run_meet(home, source).stdout
    _commit(source, "two")
    assert "Recargar" in _run_meet(home, source).stdout
    assert manifest.read_text() == "two"


def test_meet_refuses_an_occupied_folder(tmp_path: Path) -> None:
    (tmp_path / "ponki-meet").mkdir()
    (tmp_path / "ponki-meet/mine.txt").write_text("keep")
    assert _run_meet(tmp_path, tmp_path / "none").returncode != 0
    assert (tmp_path / "ponki-meet/mine.txt").read_text() == "keep"
