"""Approving agent results from Telegram (ADR-0016).

Only what ADR-0010 lets the owner approve: an agent job's result in WAITING_APPROVAL, bound to
its ``result_sha256``. Never a submission or any other external action. Commands are parsed
here, deterministically: the agent that answers questions never takes part in a decision.

The worker drops the id of each job that ends waiting for approval in a local inbox; the bot
announces it. No polling of the API: Neon stays asleep while nothing happens.
"""

import json
import os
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
from ponki_worker.telegram import Fmt, format_ai_reply, human_bytes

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
    if path.is_symlink():
        raise ConfigurationError(f"{path} must not be a symbolic link")
    if not path.exists():
        return None
    if not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ConfigurationError(f"{path} must be private: chmod 600 {path}")
    try:
        return parse_admin_token(path.read_text(encoding="utf-8").strip())
    except (OSError, UnicodeError):
        raise ConfigurationError(f"cannot read {path}") from None


def save_admin_token(config_dir: Path, token: SecretStr) -> None:
    """Create a private credential without replacing an existing file."""
    path = config_dir / ADMIN_TOKEN_FILE
    try:
        config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(
            path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)
        ) as f:
            f.write(token.get_secret_value() + "\n")
    except OSError:
        raise ConfigurationError(f"cannot create {path} without overwriting") from None


@dataclass
class Approver:
    """Admin calls the bot needs; built by the CLI around PonkiClient."""

    fetch: Callable[[UUID], Awaitable[tuple[JobView, list[ArtifactView]]]]
    decide: Callable[[UUID, str, bool], Awaitable[JobView]]
    waiting: Callable[[], Awaitable[list[JobView]]]
    artifacts_dir: Path


def describe(
    job: JobView, files: list[ArtifactView], artifacts_dir: Path, *, html: bool = False
) -> str:
    """What the decision covers. Everything here was produced by an agent."""
    fmt = Fmt(html=html)
    result = job.result or {}
    summary = clean_text(str(result.get("summary") or json.dumps(result, ensure_ascii=False)))
    if len(summary) > SUMMARY_CHARS:
        summary = summary[:SUMMARY_CHARS].rstrip() + "…"

    sections = [
        f"🔏 {fmt.b('Resultado para aprobar')}\n"
        f"{fmt.i(f'{job.type.value} · trabajo {str(job.id)[:8]}')}",
        format_ai_reply(summary, html=html),
    ]
    if files:
        file_lines = [fmt.b("Archivos")]
        directory = artifacts_dir / str(job.id)
        for item in files:
            ok = verify(directory, item.name, item.sha256)
            status = "✅ coincide" if ok else "⚠️ NO COINCIDE EN LA PC"
            file_lines.append(
                f"• {fmt.code(item.name)} · {human_bytes(item.size_bytes)} · {status}"
            )
        sections.append("\n".join(file_lines))
    sha = job.result_sha256 or ""
    key = code(sha)
    sections.append(
        "\n".join(
            [
                fmt.b("Decidir"),
                f"• Aprobar: {fmt.code(f'/aprobar {key}')}",
                f"• Rechazar: {fmt.code(f'/rechazar {key}')}",
                fmt.i("Solo aprueba este resultado; no entrega ni ejecuta nada."),
            ]
        )
    )
    return "\n\n".join(sections)
