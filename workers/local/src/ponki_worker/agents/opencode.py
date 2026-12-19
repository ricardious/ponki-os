"""OpenCode 2.x standalone agent with an ephemeral credential store."""

import json
import re
import subprocess
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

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


def permissions(*, files: bool = False, writable: bool = False) -> list[dict[str, str]]:
    """OpenCode 2 applies the last matching rule."""
    rules = [{"action": "*", "resource": "*", "effect": "deny"}]
    if files:
        actions = ["read", "glob", "grep", "list"]
        if writable:
            actions.append("edit")
        rules.extend({"action": action, "resource": "*", "effect": "allow"} for action in actions)
    return rules


def credential(data: bytes | None, provider: str) -> dict | None:
    """Select just the requested integration, including previously saved API keys."""
    if not data:
        return None
    entry = json.loads(data).get(provider)
    if not isinstance(entry, dict):
        return None
    if entry.get("type") == "api" and isinstance(entry.get("key"), str) and entry["key"]:
        return {
            "id": provider,
            "integrationID": provider,
            "label": "PonkiOS",
            "active": True,
            "value": {"type": "key", "key": entry["key"]},
        }
    if (
        entry.get("integrationID") == provider
        and entry.get("active")
        and isinstance(entry.get("value"), dict)
    ):
        return entry
    return None


class OpenCodeSettings(BaseModel):
    """Local choice of the owner; never comes from the API."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(pattern=r"^[\w.-]+/[\w./:@-]+$")
    allowed_hosts: frozenset[str] = Field(min_length=1, max_length=5)
    # Provider-specific reasoning effort (provider/model#variant), e.g. "low": a model that
    # thinks without limit can spend the whole output budget before answering.
    variant: str | None = Field(default=None, pattern=r"^[a-z]{2,16}$")


class OpenCodeAdapter:
    name: ClassVar[str] = "opencode"
    job_type: ClassVar[JobType] = JobType.AGENT_OPENCODE
    capability: ClassVar[Capability] = Capability.AGENT_OPENCODE

    def __init__(self, paths: AgentPaths, *, profile: OpenCodeSettings | None = None) -> None:
        self._profile = profile
        self._home = paths.session(self.name)

    @property
    def auth_file(self) -> Path:
        return self._home / "opencode" / "auth.json"

    @property
    def settings_file(self) -> Path:
        return self._home / "settings.json"

    def settings(self) -> OpenCodeSettings | None:
        if self._profile is not None:
            return self._profile
        try:
            return OpenCodeSettings.model_validate_json(self.settings_file.read_bytes())
        except (OSError, ValidationError):
            return None

    def profiles(self) -> dict[str, OpenCodeSettings]:
        profiles = {}
        path = self._home / "profiles.json"
        if path.exists():
            saved = TypeAdapter(list[OpenCodeSettings]).validate_json(path.read_bytes())
            profiles.update({item.model: item for item in saved})
        if current := self.settings():
            profiles[current.model] = current
        return profiles

    def save_settings(self, settings: OpenCodeSettings) -> None:
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        profiles = self.profiles()
        profiles[settings.model] = settings
        data = [item.model_dump(mode="json") for item in profiles.values()]
        write_private(self._home / "profiles.json", json.dumps(data).encode())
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
        if not credential(auth, provider):
            return f"no session for provider {provider}; run: ponki agent login opencode"
        if not supported(binary):
            return "unsupported opencode version (2.x required)"
        return None

    def login_command(self) -> tuple[list[str], dict[str, str]]:
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        argv = [str(self.binary() or "opencode"), "auth", "login", "--standalone"]
        if settings := self.settings():
            argv.append(settings.model.split("/", 1)[0])
        return argv, {
            "XDG_DATA_HOME": str(self._home),
            "HOME": str(self._home),
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
        }

    def save_login(self) -> bool:
        """Capture only the active account for the local model, never logging the export."""
        settings = self.settings()
        binary = self.binary()
        if not settings or not binary:
            return False
        provider = settings.model.split("/", 1)[0]
        _, env = self.login_command()
        try:
            result = subprocess.run(  # noqa: S603
                [str(binary), "auth", "export", provider, "--standalone"],
                env=env,
                cwd=self._home,
                capture_output=True,
                check=True,
                timeout=15,
            )
            entries = json.loads(result.stdout)
            if not isinstance(entries, list):
                return False
            for entry in entries:
                if (
                    isinstance(entry, dict)
                    and entry.get("active")
                    and entry.get("integrationID") == provider
                ):
                    saved = json.loads(read_auth(self.auth_file) or b"{}")
                    saved[provider] = entry
                    self.auth_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    write_private(self.auth_file, json.dumps(saved).encode())
                    return True
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        return False

    def spec(self, payload: AgentRunPayload, *, workspace: Path, state: Path) -> SandboxSpec:
        binary, settings = self.binary(), self.settings()
        if binary is None or settings is None or not supported(binary):
            raise FileNotFoundError("OpenCode 2.x required")
        writable = payload.mode is AgentMode.WORKSPACE_WRITE
        model = settings.model + (f"#{settings.variant}" if settings.variant else "")
        config = {
            "autoupdate": False,
            "share": "disabled",
            "model": model,
            "small_model": model,
            "permissions": permissions(files=True, writable=writable),
        }
        account = credential(
            read_auth(state / self.auth_file.name), settings.model.split("/", 1)[0]
        )
        if not account:
            raise FileNotFoundError("OpenCode integration unavailable")
        selected = state / "selected.json"
        write_private(selected, json.dumps([account]).encode())
        image_args = tuple(
            arg
            for img in workspace_images(workspace)
            for arg in ("--file", f"/workspace/{img.name}")
        )
        return SandboxSpec(
            argv=(
                "/usr/bin/bash",
                "-ec",
                "/opt/opencode auth import /opt/account.json --standalone </dev/null >/dev/null; "
                "exec /opt/opencode run --standalone --format json --title ponki "
                '--model "$1" "${@:2}"',
                "ponki",
                model,
                *image_args,
            ),
            workspace=workspace,
            timeout_seconds=payload.timeout_seconds,
            workspace_writable=writable,
            allowed_hosts=settings.allowed_hosts,
            mounts=(Mount(binary, "/opt/opencode"), Mount(selected, "/opt/account.json")),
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


def supported(binary: Path) -> bool:
    return bool(re.match(r"^(?:opencode )?v?2\.", version(binary)))


def version(binary: Path) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - binary located by this module, fixed arguments
            [str(binary), "--version"], capture_output=True, text=True, timeout=20, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip()
