"""OpenCode adapter. Events and permissions checked against 1.19.6 (evidence 0006).

The published documentation describes version 2; this adapter refuses other major versions
because the permission schema, which removes the shell, is different there.
"""

import json
import re
import subprocess
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ponki_contracts.jobs import AgentMode, AgentRunPayload, Capability, JobType
from ponki_worker.agents.base import (
    AgentOutput,
    AgentPaths,
    find_binary,
    is_elf,
    json_events,
    read_auth,
    write_private,
)
from ponki_worker.agents.codex import make_usage
from ponki_worker.isolation import Mount, SandboxSpec

DATA_HOME = "/home/agent/.local/share/opencode"
READ_PERMISSIONS = {"*": "deny", "read": "allow", "glob": "allow", "grep": "allow", "list": "allow"}


class OpenCodeSettings(BaseModel):
    """Local choice of the owner; never comes from the API."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(pattern=r"^[\w.-]+/[\w./:@-]+$")
    allowed_hosts: frozenset[str] = Field(min_length=1, max_length=5)
    # Provider-specific reasoning effort (opencode run --variant), e.g. "low": a model that
    # thinks without limit can spend the whole output budget before answering.
    variant: str | None = Field(default=None, pattern=r"^[a-z]{2,16}$")


class OpenCodeAdapter:
    name: ClassVar[str] = "opencode"
    job_type: ClassVar[JobType] = JobType.AGENT_OPENCODE
    capability: ClassVar[Capability] = Capability.AGENT_OPENCODE

    def __init__(self, paths: AgentPaths) -> None:
        self._home = paths.session(self.name)

    @property
    def auth_file(self) -> Path:
        return self._home / "opencode" / "auth.json"

    @property
    def settings_file(self) -> Path:
        return self._home / "settings.json"

    def settings(self) -> OpenCodeSettings | None:
        try:
            return OpenCodeSettings.model_validate_json(self.settings_file.read_bytes())
        except (OSError, ValidationError):
            return None

    def save_settings(self, settings: OpenCodeSettings) -> None:
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_private(self.settings_file, settings.model_dump_json().encode())

    @staticmethod
    def binary() -> Path | None:
        home = Path.home()
        found = find_binary(
            "opencode", home / ".opencode/bin/opencode", home / ".local/bin/opencode"
        )
        return found if found is not None and is_elf(found) else None

    def problem(self) -> str | None:
        binary = self.binary()
        if binary is None:
            return "opencode native binary not found"
        settings = self.settings()
        if settings is None:
            return "no model chosen; run: ponki agent configure-opencode"
        auth = read_auth(self.auth_file)
        provider = settings.model.split("/", 1)[0]
        if auth is None or provider not in json.loads(auth):
            return f"no session for provider {provider}; run: ponki agent login opencode"
        if not re.match(r"^1\.", version(binary)):
            return "unsupported opencode version (1.x required)"
        return None

    def login_command(self) -> tuple[list[str], dict[str, str]]:
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        argv = [str(self.binary() or "opencode"), "auth", "login", "--pure"]
        if settings := self.settings():
            argv += ["--provider", settings.model.split("/", 1)[0]]
        return argv, {"XDG_DATA_HOME": str(self._home)}

    def spec(self, payload: AgentRunPayload, *, workspace: Path, state: Path) -> SandboxSpec:
        binary, settings = self.binary(), self.settings()
        if binary is None or settings is None:
            raise FileNotFoundError("opencode")
        writable = payload.mode is AgentMode.WORKSPACE_WRITE
        config = {
            "autoupdate": False,
            "share": "disabled",
            "model": settings.model,
            "small_model": settings.model,
            "permission": READ_PERMISSIONS | ({"edit": "allow"} if writable else {}),
        }
        return SandboxSpec(
            # A fixed title avoids one extra model call per run.
            argv=(
                "/opt/opencode",
                *("run", "--format", "json", "--pure", "--title", "ponki"),
                *(("--variant", settings.variant) if settings.variant else ()),
            ),
            workspace=workspace,
            timeout_seconds=payload.timeout_seconds,
            workspace_writable=writable,
            allowed_hosts=settings.allowed_hosts,
            mounts=(Mount(binary, "/opt/opencode"), Mount(state, DATA_HOME, writable=True)),
            env={
                "OPENCODE_CONFIG_CONTENT": json.dumps(config),
                "OPENCODE_DISABLE_AUTOUPDATE": "1",
                "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
                "OPENCODE_DISABLE_MODELS_FETCH": "1",
                "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            },
            stdin=payload.prompt.encode(),
        )

    def parse(self, stdout: bytes) -> AgentOutput | None:
        texts: list[str] = []
        tokens_in = tokens_out = 0
        finished = cut = False
        for event in json_events(stdout):
            kind = event.get("type")
            raw = event.get("part")
            part = raw if isinstance(raw, dict) else {}
            if kind == "step_start":
                texts, finished, cut = [], False, False
            elif kind == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            elif kind == "step_finish":
                finished = part.get("reason") == "stop"
                cut = part.get("reason") == "length"
                tokens = part.get("tokens")
                if isinstance(tokens, dict) and (
                    usage := make_usage(tokens.get("input"), tokens.get("output"))
                ):
                    tokens_in += usage.input_tokens
                    # Codex counts cached input inside input_tokens; OpenCode reports it apart.
                    cache = tokens.get("cache")
                    if isinstance(cache, dict) and (
                        cached := make_usage(cache.get("read"), cache.get("write"))
                    ):
                        tokens_in += cached.input_tokens + cached.output_tokens
                    tokens_out += usage.output_tokens
                    # Also reported apart, and billed as output.
                    reasoning = tokens.get("reasoning")
                    if extra := make_usage(0, reasoning):
                        tokens_out += extra.output_tokens
            elif kind == "error":
                return None
        text = "\n".join(texts)
        if not text or not (finished or cut):
            return None
        return AgentOutput(text, make_usage(tokens_in, tokens_out), complete=finished)


def version(binary: Path) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - binary located by this module, fixed arguments
            [str(binary), "--version"], capture_output=True, text=True, timeout=20, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip()
