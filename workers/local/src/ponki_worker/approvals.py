"""Approving agent results from Telegram (ADR-0016).

Only what ADR-0010 lets the owner approve: an agent job's result in WAITING_APPROVAL, bound to
its ``result_sha256``. Never a submission or any other external action. Commands are parsed
here, deterministically: the agent that answers questions never takes part in a decision.

The worker drops the id of each job that ends waiting for approval in a local inbox; the bot
announces it. No polling of the API: Neon stays asleep while nothing happens.
"""

import json
import stat
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import SecretStr

from ponki_contracts.jobs import ArtifactView, JobStatus, JobView
from ponki_worker.academic.session import write_private
from ponki_worker.agents.artifacts import verify
from ponki_worker.agents.base import clean_text
from ponki_worker.errors import ConfigurationError
from ponki_worker.executor import JobOutcome
from ponki_worker.settings import parse_admin_token

CODE_CHARS = 8
SUMMARY_CHARS = 1500
ADMIN_TOKEN_FILE = "admin.token"  # noqa: S105 - a file name, not a secret


def code(result_sha256: str) -> str:
    """Short, version-bound: a different result has a different code."""
    return result_sha256[:CODE_CHARS]


class ApprovalInbox:
    """Jobs the worker finished in WAITING_APPROVAL that the bot has not announced yet."""

    def __init__(self, data_dir: Path) -> None:
        self.directory = data_dir / "telegram" / "approvals"

    def record(self, outcome: JobOutcome) -> None:
        if outcome.ack_status is JobStatus.WAITING_APPROVAL:
            body = {"job_id": str(outcome.job_id), "at": datetime.now(UTC).isoformat()}
            write_private(self.directory / f"{outcome.job_id}.json", json.dumps(body))

    def pending(self) -> list[UUID]:
        found = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                found.append(UUID(path.stem))
            except ValueError:
                path.unlink(missing_ok=True)
        return found

    def done(self, job_id: UUID) -> None:
        (self.directory / f"{job_id}.json").unlink(missing_ok=True)


def load_admin_token(config_dir: Path) -> SecretStr | None:
    """None when approvals from Telegram are not enabled on this PC."""
    path = config_dir / ADMIN_TOKEN_FILE
    if not path.exists():
        return None
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ConfigurationError(f"{path} must be private: chmod 600 {path}")
    try:
        return parse_admin_token(path.read_text(encoding="utf-8").strip())
    except OSError:
        raise ConfigurationError(f"cannot read {path}") from None


@dataclass
class Approver:
    """Admin calls the bot needs; built by the CLI around PonkiClient."""

    fetch: Callable[[UUID], Awaitable[tuple[JobView, list[ArtifactView]]]]
    decide: Callable[[UUID, str, bool], Awaitable[JobView]]
    waiting: Callable[[], Awaitable[list[JobView]]]
    artifacts_dir: Path


def describe(job: JobView, files: list[ArtifactView], artifacts_dir: Path) -> str:
    """What the decision covers. Everything here was produced by an agent."""
    result = job.result or {}
    summary = clean_text(str(result.get("summary") or json.dumps(result, ensure_ascii=False)))
    if len(summary) > SUMMARY_CHARS:
        summary = summary[:SUMMARY_CHARS].rstrip() + "…"
    lines = [
        f"🔏 Resultado para aprobar · {job.type.value}",
        f"Trabajo {job.id}",
        "",
        summary,
    ]
    if files:
        lines.append("")
        lines.append("Archivos:")
        directory = artifacts_dir / str(job.id)
        for item in files:
            local = "ok" if verify(directory, item.name, item.sha256) else "NO COINCIDE EN LA PC"
            lines.append(f"• {item.name} · {item.size_bytes} bytes · {local}")
    sha = job.result_sha256 or ""
    lines += [
        "",
        f"Para aprobar: /aprobar {code(sha)}",
        f"Para rechazar: /rechazar {code(sha)}",
        "Solo aprueba este resultado; no entrega ni ejecuta nada.",
    ]
    return "\n".join(lines)
