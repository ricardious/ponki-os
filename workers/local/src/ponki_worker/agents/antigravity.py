"""Google Antigravity CLI, isolated from the desktop session and keyring."""

import json
import re
import subprocess
from pathlib import Path
from typing import ClassVar

from ponki_contracts.jobs import AgentMode, AgentRunPayload, Capability, JobType
from ponki_worker.agents.base import (
    AgentOutput,
    AgentPaths,
    find_binary,
    is_elf,
    json_events,
    read_auth,
    workspace_images,
    write_private,
)
from ponki_worker.agents.codex import make_usage
from ponki_worker.isolation import Mount, SandboxSpec

MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
PROFILE = ".gemini/antigravity-cli"
LEGACY_FILENAME = "antigravity-oauth-token"
UNIFIED_FILENAME = LEGACY_FILENAME + "-unified"
UNIFIED_MARKER = ".gemini/antigravity-unified-session"
NO_KEYRING = "unix:path=/nonexistent/ponki-dbus"


class AntigravityAdapter:
    name: ClassVar[str] = "antigravity"
    job_type: ClassVar[JobType] = JobType.AGENT_ANTIGRAVITY
    capability: ClassVar[Capability] = Capability.AGENT_ANTIGRAVITY

    def __init__(
        self, paths: AgentPaths, *, model: str | None = None, effort: str | None = None
    ) -> None:
        self._model = model
        self._effort = effort
        self._home = paths.session(self.name)

    @staticmethod
    def binary() -> Path | None:
        path = find_binary("agy", Path.home() / ".local/bin/agy")
        return path if path and is_elf(path) else None

    @property
    def auth_file(self) -> Path:
        profile = self._home / PROFILE
        legacy = profile / LEGACY_FILENAME
        unified = profile / UNIFIED_FILENAME
        # agy selects the unified profile by marker, even if a legacy token remains.
        if (self._home / UNIFIED_MARKER).exists() or (not legacy.exists() and unified.exists()):
            return unified
        return legacy

    def model(self) -> str | None:
        if self._model:
            return self._model
        path = self._home / "model"
        if not path.exists():
            return None
        model = path.read_text().strip()
        if not MODEL_ID.fullmatch(model):
            raise ValueError("invalid Antigravity model")
        return model

    def login_command(self) -> tuple[list[str], dict[str, str]]:
        self.auth_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._home.chmod(0o700)
        return [str(self.binary() or "agy"), "login", "--no-browser"], self.environment()

    def environment(self) -> dict[str, str]:
        return {
            "HOME": str(self._home),
            "PATH": "/usr/bin:/bin",
            "DBUS_SESSION_BUS_ADDRESS": NO_KEYRING,
            "XDG_CONFIG_HOME": str(self._home / ".config"),
            "LANG": "C.UTF-8",
        }

    def problem(self) -> str | None:
        binary = self.binary()
        if not binary:
            return "agy native binary not found"
        try:
            self.model()
        except (ValueError, OSError):
            return "invalid Antigravity model configuration"
        auth = self.auth_file
        if not read_auth(auth, opaque=True) or auth.stat().st_mode & 0o077:
            return "no private session; run: ponki agent login antigravity"
        try:
            subprocess.run(  # noqa: S603
                [str(binary), "login", "--status"],
                env=self.environment(),
                cwd=self._home,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return "invalid session; run: ponki agent login antigravity"
        return None

    def spec(self, payload: AgentRunPayload, *, workspace: Path, state: Path) -> SandboxSpec:
        binary = self.binary()
        if binary is None:
            raise FileNotFoundError("agy")
        model = self.model()
        writable = payload.mode is AgentMode.WORKSPACE_WRITE
        imgs = workspace_images(workspace)
        allow = ["read_file(/workspace)"]
        if imgs:
            allow.append("read_file(/workspace/*)")
            allow.extend(f"read_file(/workspace/{img.name})" for img in imgs)
        deny = ["command(*)", "read_file(/home/agent)", "write_file(/home/agent)", "mcp(*)"]
        if writable:
            allow.append("write_file(/workspace)")
        else:
            deny.append("write_file(*)")
        settings = {"permissions": {"allow": allow, "deny": deny}}
        content = payload.prompt
        if imgs:
            paths_list = ", ".join(f"/workspace/{img.name}" for img in imgs)
            content = (
                "Antes de responder, abre y lee obligatoriamente con la herramienta read_file "
                f"todas estas imágenes locales: {paths_list}.\n\n{payload.prompt}"
            )
        message = {"event": "user", "message": {"content": content}}
        mounts = [
            Mount(binary, "/opt/agy"),
            Mount(state, f"/home/agent/{PROFILE}", writable=True),
        ]
        # The sandbox has a fresh HOME. Only marker presence matters to agy 1.5.30.
        # Use the filename copied under the session lock, never mount the real HOME.
        if (state / UNIFIED_FILENAME).is_file():
            marker = state / "unified-marker"
            write_private(marker, b"")
            mounts.append(Mount(marker, f"/home/agent/{UNIFIED_MARKER}"))
        return SandboxSpec(
            argv=(
                "/opt/agy",
                "--settings",
                json.dumps(settings),
                *(("--model", model) if model else ()),
                *(("--effort", self._effort) if self._effort else ()),
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--disable-slash-commands",
                "--print-timeout",
                f"{payload.timeout_seconds}s",
            ),
            workspace=workspace,
            workspace_writable=writable,
            timeout_seconds=payload.timeout_seconds,
            allowed_hosts=frozenset(
                {
                    "oauth2.googleapis.com",
                    "www.googleapis.com",
                    "aicode.googleapis.com",
                    "cloudcode-pa.googleapis.com",
                    "daily-cloudcode-pa.googleapis.com",
                    "antigravity.googleapis.com",
                }
            ),
            mounts=tuple(mounts),
            env={"DBUS_SESSION_BUS_ADDRESS": NO_KEYRING},
            stdin=(json.dumps(message) + "\n").encode(),
        )

    def parse(self, stdout: bytes) -> AgentOutput | None:
        result = None
        for event in json_events(stdout):
            if event.get("event") == "result":
                result = event.get("result")
        if not isinstance(result, dict) or result.get("status") != "SUCCESS":
            return None
        response = result.get("response")
        if not isinstance(response, str) or not response.strip():
            return None
        usage = result.get("usage")
        counts = (
            make_usage(usage.get("input_tokens"), usage.get("output_tokens"))
            if isinstance(usage, dict)
            else None
        )
        return AgentOutput(response.strip(), counts)
