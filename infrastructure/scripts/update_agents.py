"""Explicit, Linux-only CLI maintenance. Never run from an agent or Telegram."""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

COMMANDS = {"agy": "update", "codex": "update", "opencode": "upgrade"}
PAUSE = (
    "ponki-academic-sync.timer",
    "ponki-academic-autosubmit.timer",
    "ponki-academic-quizzes.timer",
    "ponki-telegram-bot.service",
    "ponki-worker.service",
)
BUSY = (
    "ponki-academic-sync.service",
    "ponki-academic-autosubmit.service",
    "ponki-academic-quizzes.service",
    "ponki-agent-*.service",
)


def binary(name: str) -> Path | None:
    found = shutil.which(name)
    if found:
        return Path(found).absolute()
    dirs = [Path.home() / ".local/bin"]
    if name == "opencode":
        dirs.insert(0, Path.home() / ".opencode/bin")
    return next(
        (d / name for d in dirs if (d / name).is_file() and os.access(d / name, os.X_OK)), None
    )


def read(*args: str, timeout: int = 15, include_stderr: bool = False) -> str:
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True)  # noqa: S603
    return result.stdout + (result.stderr if include_stderr else "")


def version(path: Path) -> str:
    match = re.search(
        r"\b[vV]?(\d+\.\d+\.\d+(?:[-+][\w.\-]+)?)",
        read(str(path), "--version", include_stderr=True),
    )
    if not match:
        raise RuntimeError("No se pudo comprobar la versión.")
    return match[1]


def update(name: str, path: Path) -> None:
    before = version(path)
    print(f"{name} · {before} ({path})", flush=True)
    command = COMMANDS[name]
    args = [str(path), command]
    # An older Codex treats unknown commands as prompts. Never send it one.
    if name == "codex" and path.resolve().as_posix().endswith(
        "/node_modules/@openai/codex/bin/codex.js"
    ):
        npm = shutil.which("npm")
        if (
            not npm
            or (Path(read(npm, "root", "-g").strip()) / "@openai/codex/bin/codex.js").resolve()
            != path.resolve()
        ):
            raise RuntimeError("Actualiza Codex con el gestor que lo instaló.")
        args = [npm, "install", "-g", "@openai/codex@latest"]
    elif not re.search(
        rf"(?m)^\s*{command}(?:,|\s|$)", read(str(path), "--help", include_stderr=True)
    ):
        raise RuntimeError("Esta CLI requiere actualizar con su gestor de instalación.")
    subprocess.run(args, check=True, timeout=600)  # noqa: S603
    after = version(path)
    print(f"{name} · {before} → {after}" if before != after else f"{name} · {after} sin cambios")


@contextmanager
def maintenance() -> Iterator[None]:
    config = Path(
        os.environ.get("PONKI_CONFIG_DIR")
        or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ponki"
    )
    data = Path(
        os.environ.get("PONKI_DATA_DIR")
        or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "ponki"
    )
    config.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as stack:
        for folder, lock in [
            (config, ".update-agents.lock"),
            (data / "quizzes", "auto_quiz.lock"),
            (config / "agents/antigravity/.gemini/antigravity-cli", ".lock"),
            (config / "agents/codex", ".lock"),
            (config / "agents/opencode/opencode", ".lock"),
        ]:
            if folder.is_dir():
                handle = stack.enter_context((folder / lock).open("a"))
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RuntimeError("Hay una actualización, examen o agente en curso.") from None
        ctl = shutil.which("systemctl")
        if not ctl:
            yield
            return

        def active(*units: str) -> set[str]:
            lines = read(
                ctl,
                "--user",
                "list-units",
                "--state=active,activating,reloading,deactivating",
                "--no-pager",
                "--plain",
                "--no-legend",
                *units,
            )
            return {line.split()[0] for line in lines.splitlines() if line.strip()}

        if active(*BUSY):
            raise RuntimeError("Hay trabajo académico o un agente en curso. Espera a que termine.")
        running = active(*PAUSE)
        paused = [unit for unit in PAUSE if unit in running]
        try:
            if paused:
                read(ctl, "--user", "stop", *paused, timeout=120)
            if active(*BUSY):
                raise RuntimeError("Se inició un trabajo. Espera a que termine.")
            yield
        finally:
            if paused:
                read(ctl, "--user", "start", *paused, timeout=120)


def main() -> int:
    if not sys.platform.startswith("linux"):
        sys.exit("La actualización de agentes requiere Linux.")
    parser = argparse.ArgumentParser(description="Actualizar agentes instalados en Linux.")
    parser.add_argument("agent", nargs="?", choices=[*COMMANDS, "antigravity"])
    choice = parser.parse_args().agent
    if choice == "antigravity":
        choice = "agy"
    found = {}
    for name in [choice] if choice else COMMANDS:
        if path := binary(name):
            found[name] = path
        else:
            print(f"{name} no está instalado. Omitido.")
    if not found:
        return 1
    failed = False
    with maintenance():
        for name, path in found.items():
            try:
                update(name, path)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                failed = True
                print(f"Error al actualizar {name}. {exc}", file=sys.stderr)
    print("Comprueba las sesiones con uv run ponki agent status y abre /model en Telegram.")
    return int(failed)


def interrupt(*_args: object) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"No se pudo completar el mantenimiento. Revisa los servicios de usuario. {exc}")
