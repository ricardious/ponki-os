"""Codex CLI adapter. Event shapes checked against codex-cli 0.172.0 (evidence 0006)."""

from pathlib import Path
from typing import ClassVar

from ponki_contracts.jobs import AgentMode, AgentRunPayload, AgentUsage, Capability, JobType
from ponki_worker.agents.base import (
    AgentOutput,
    AgentPaths,
    find_binary,
    is_elf,
    json_events,
    read_auth,
    workspace_images,
)
from ponki_worker.isolation import Mount, SandboxSpec

ALLOWED_HOSTS = frozenset({"chatgpt.com", "api.openai.com", "auth.openai.com"})
CODEX_HOME = "/home/agent/.codex"
# Nothing that spends more of the subscription, adds tools or runs outside Codex's sandbox.
DISABLED_FEATURES = (
    "apps",
    "browser_use",
    "computer_use",
    "goals",
    "hooks",
    "image_generation",
    "multi_agent",
    "plugins",
    "remote_plugin",
    "skill_mcp_dependency_install",
)
SANDBOX = {AgentMode.READ_ONLY: "read-only", AgentMode.WORKSPACE_WRITE: "workspace-write"}


def native_binary() -> Path | None:
    """The npm launcher needs Node; the sandbox mounts the native build it wraps."""
    found = find_binary("codex", Path.home() / ".local" / "bin" / "codex")
    if found is None or is_elf(found):
        return found
    package = found.parent.parent
    pattern = "node_modules/@openai/codex-linux-*/vendor/*/bin/codex"
    return next((p for p in sorted(package.glob(pattern)) if is_elf(p)), None)


class CodexAdapter:
    name: ClassVar[str] = "codex"
    job_type: ClassVar[JobType] = JobType.AGENT_CODEX
    capability: ClassVar[Capability] = Capability.AGENT_CODEX

    def __init__(
        self, paths: AgentPaths, *, model: str | None = None, effort: str | None = None
    ) -> None:
        self._model = model
        self._effort = effort
        self._home = paths.session(self.name)

    @property
    def auth_file(self) -> Path:
        return self._home / "auth.json"

    def problem(self) -> str | None:
        if native_binary() is None:
            return "codex native binary not found"
        if read_auth(self.auth_file) is None:
            return "no session; run: ponki agent login codex"
        return None

    def login_command(self) -> tuple[list[str], dict[str, str]]:
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        argv = [
            str(native_binary() or "codex"),
            *("-c", "cli_auth_credentials_store=file"),
            *("login", "--device-auth"),
        ]
        return argv, {"CODEX_HOME": str(self._home)}

    def spec(self, payload: AgentRunPayload, *, workspace: Path, state: Path) -> SandboxSpec:
        binary = native_binary()
        if binary is None:
            raise FileNotFoundError("codex")
        argv = [
            "/opt/codex/bin/codex",
            "exec",
            "--strict-config",  # an option renamed by an update must fail, not be ignored
            "--json",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            *("--sandbox", SANDBOX[payload.mode]),
            *("-C", "/workspace"),
            *("-c", "approval_policy=never"),
            *("-c", "cli_auth_credentials_store=file"),
            *("-c", "web_search=disabled"),
        ]
        if self._model:
            argv += ["--model", self._model]
        if self._effort:
            argv += ["-c", f'model_reasoning_effort="{self._effort}"']
        for feature in DISABLED_FEATURES:
            argv += ["--disable", feature]
        for img in workspace_images(workspace):
            argv += ["-i", f"/workspace/{img.name}"]
        return SandboxSpec(
            argv=(*argv, "-"),
            workspace=workspace,
            timeout_seconds=payload.timeout_seconds,
            workspace_writable=payload.mode is AgentMode.WORKSPACE_WRITE,
            allowed_hosts=ALLOWED_HOSTS,
            mounts=(
                Mount(binary.parent.parent, "/opt/codex"),
                Mount(state, CODEX_HOME, writable=True),
            ),
            env={"CODEX_HOME": CODEX_HOME},
            stdin=payload.prompt.encode(),
        )

    def parse(self, stdout: bytes) -> AgentOutput | None:
        message: str | None = None
        usage: AgentUsage | None = None
        completed = False
        for event in json_events(stdout):
            item = event.get("item")
            if event.get("type") == "item.completed" and isinstance(item, dict):
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    message = item["text"]
            elif event.get("type") == "turn.completed":
                completed = True
                raw = event.get("usage")
                if isinstance(raw, dict):
                    usage = make_usage(raw.get("input_tokens"), raw.get("output_tokens"))
            elif event.get("type") == "turn.failed":
                completed = False
        return AgentOutput(message, usage) if completed and message else None


def make_usage(input_tokens: object, output_tokens: object) -> AgentUsage | None:
    if (
        isinstance(input_tokens, int)
        and isinstance(output_tokens, int)
        and min(input_tokens, output_tokens) >= 0
    ):
        return AgentUsage(input_tokens=input_tokens, output_tokens=output_tokens)
    return None
