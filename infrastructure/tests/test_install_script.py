"""Verification tests for the interactive root ./install.sh script."""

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
