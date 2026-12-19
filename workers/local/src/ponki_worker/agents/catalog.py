"""Read-only CLI catalog discovery. Never use the owner's personal home."""

import json
import re
import subprocess
import tempfile
from pathlib import Path
from threading import Timer

from ponki_worker.agents.antigravity import MODEL_ID
from ponki_worker.agents.base import read_auth, write_private
from ponki_worker.agents.codex import CodexAdapter, native_binary
from ponki_worker.agents.opencode import OpenCodeAdapter, credential


def display_name(model: str, name: object) -> str:
    if isinstance(name, str) and re.fullmatch(r"[\w .()/:+-]{1,80}", name):
        return name
    return model


def google_models(report: str) -> dict[str, str]:
    ids = {}
    for line in report.splitlines():
        fields = line.strip(" *•│").split()
        if not fields or "@" in line:
            continue
        key = fields[0]
        if MODEL_ID.fullmatch(key) and (
            "\t" in line or "-" in key or (len(fields) == 1 and any(c.isdigit() for c in key))
        ):
            ids[key] = display_name(key, line.partition("\t")[2].strip())
    return ids


def codex_models(adapter: CodexAdapter) -> dict[str, str]:
    binary = native_binary()
    home = adapter.auth_file.parent
    if not binary or not adapter.auth_file.is_file():
        return {}
    # app-server terminates on EOF, so keep stdin open until model/list replies.
    init = {"clientInfo": {"name": "ponki", "version": "1"}}
    try:
        with subprocess.Popen(  # noqa: S603
            [str(binary), "-c", "cli_auth_credentials_store=file", "app-server"],
            env={"HOME": str(home), "CODEX_HOME": str(home), "PATH": "/usr/bin:/bin"},
            cwd=home,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as proc:
            timer = Timer(10, proc.kill)
            timer.start()
            try:
                if not proc.stdin or not proc.stdout:
                    return {}

                def send(message: dict) -> None:
                    print(json.dumps(message), file=proc.stdin, flush=True)

                send({"id": 1, "method": "initialize", "params": init})
                ids = {}
                for line in proc.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == 1 and "result" in reply:
                        send({"method": "initialized"})
                        send({"id": 2, "method": "model/list", "params": {"limit": 100}})
                    elif reply.get("id") == 2:
                        result = reply.get("result", {})
                        for item in result.get("data", []):
                            model = item.get("model") or item.get("id")
                            if (
                                not item.get("hidden")
                                and isinstance(model, str)
                                and MODEL_ID.fullmatch(model)
                            ):
                                ids[model] = display_name(model, item.get("displayName"))
                        cursor = result.get("nextCursor")
                        if not cursor or len(ids) >= 500:
                            return ids
                        send(
                            {
                                "id": 2,
                                "method": "model/list",
                                "params": {"cursor": cursor, "limit": 100},
                            }
                        )
            finally:
                timer.cancel()
                proc.kill()
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return {}


def opencode_models(adapter: OpenCodeAdapter, prefix: str) -> list[str]:
    binary = adapter.binary()
    if not binary or not adapter.auth_file.is_file():
        return []
    try:
        with tempfile.TemporaryDirectory(prefix="ponki-models-") as home:
            account = credential(read_auth(adapter.auth_file), prefix.removesuffix("/"))
            if not account:
                return []
            selected = Path(home) / "selected.json"
            write_private(selected, json.dumps([account]).encode())

            def run(*args: str) -> str:
                return subprocess.run(  # noqa: S603
                    [str(binary), *args, "--standalone"],
                    env={
                        "HOME": home,
                        "PATH": "/usr/bin:/bin",
                        "XDG_DATA_HOME": home,
                        "XDG_CONFIG_HOME": home,
                        "XDG_CACHE_HOME": home,
                        "OPENCODE_DISABLE_AUTOUPDATE": "true",
                    },
                    cwd=home,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=10,
                    check=True,
                    text=True,
                ).stdout

            run("auth", "import", str(selected))
            result = run("models")
        return [
            m
            for m in result.splitlines()
            if m.startswith(prefix) and len(m) <= 160 and re.fullmatch(r"[\w.-]+/[\w./:@-]+", m)
        ]
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []
