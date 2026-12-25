"""Operations tooling for Phase 7: local health doctor and verified data backups.

Everything here stays strictly on the PC, makes zero model calls, and never backs up secrets
from ~/.config/ponki/ (only irreplaceable local academic/state data in ~/.local/share/ponki/).
"""

import hashlib
import io
import json
import os
import shutil
import stat
import tarfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ponki_worker.academic.alerts import STALE_AFTER, utcnow
from ponki_worker.academic.sync import SnapshotStore
from ponki_worker.agents import AgentPaths, agent_problems
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.notes import NotesStore

CheckStatus = Literal["ok", "warn", "fail"]

BACKUP_FORMAT_VERSION = 1
_SECRET_FILES = (
    "worker.json",
    "admin.token",
    "telegram.token",
    "telegram.json",
    "rclone.conf",
    "live.token",
    "calendar.json",
    "dashboard.token",
    "academic/session.json",
)
_OPTIONAL_BINARIES = (
    ("ffmpeg", "class recordings (ADR-0018)"),
    ("rclone", "Google Drive transcripts (ADR-0018)"),
    ("pdftotext", "PDF study notes (ADR-0013)"),
    ("dot", "diagrams in PDF drafts"),
    ("tesseract", "assignment briefs that are images or scans"),
    ("bwrap", "agent sandbox isolation (ADR-0009)"),
    ("pasta", "agent network allowlist proxy (ADR-0009)"),
)
_EXCLUDED_TOP_DIRS = frozenset({"logs", "runs", "models"})


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str


@dataclass(frozen=True, slots=True)
class BackupFileEntry:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class BackupSummary:
    archive: Path
    created_at: str
    file_count: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class BackupVerification:
    ok: bool
    created_at: str | None
    file_count: int
    total_bytes: int
    problems: tuple[str, ...]


# ---------------------------------------------------------------- ponki doctor


async def run_doctor(
    config_dir: Path,
    data_dir: Path,
    *,
    check_api: Callable[[], Awaitable[bool]] | None = None,
    check_agents: Callable[[AgentPaths], Awaitable[dict[str, str | None]]] = agent_problems,
    which: Callable[[str], str | None] = shutil.which,
    now: Callable[[], datetime] = utcnow,
) -> list[CheckResult]:
    """Run local security, configuration and readiness checks without calling any model."""
    results: list[CheckResult] = []
    current = now()

    # 1. Secret file permissions (must be 0600 — never readable by group/others).
    bad_perms: list[str] = []
    present_secrets = 0
    secret_candidates = [config_dir / rel for rel in _SECRET_FILES]
    agents_cfg = config_dir / "agents"
    if agents_cfg.is_dir():
        secret_candidates.extend(sorted(agents_cfg.rglob("*.json")))
    for path in secret_candidates:
        if not path.is_file():
            continue
        present_secrets += 1
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            bad_perms.append(f"{path.relative_to(config_dir)} ({oct(mode)})")
    if bad_perms:
        results.append(
            CheckResult(
                "Secret permissions",
                "fail",
                "Not private (run chmod 600): " + ", ".join(bad_perms),
            )
        )
    elif present_secrets:
        results.append(
            CheckResult(
                "Secret permissions",
                "ok",
                f"{present_secrets} config file(s) private (0600)",
            )
        )
    else:
        results.append(
            CheckResult(
                "Secret permissions",
                "warn",
                f"No credentials found under {config_dir}",
            )
        )

    # 2. Cloud API health (optional when --offline).
    if check_api is not None:
        try:
            healthy = await check_api()
            results.append(
                CheckResult(
                    "Cloud API",
                    "ok" if healthy else "fail",
                    "Reachable (/health ok)" if healthy else "Unexpected /health response",
                )
            )
        except Exception as exc:
            results.append(CheckResult("Cloud API", "fail", f"Unreachable: {exc}"))

    # 3. UEDi snapshot freshness.
    try:
        snapshot = SnapshotStore(data_dir).load()
    except PonkiError as exc:
        results.append(CheckResult("UEDi snapshot", "fail", str(exc)))
    else:
        if snapshot is None:
            results.append(
                CheckResult("UEDi snapshot", "warn", "Not synchronized yet (ponki academic sync)")
            )
        else:
            age = current - snapshot.taken_at
            hours = max(0, int(age.total_seconds() // 3600))
            if age > STALE_AFTER:
                results.append(
                    CheckResult(
                        "UEDi snapshot",
                        "warn",
                        f"Stale ({hours} h old); check ponki-academic-sync.timer",
                    )
                )
            elif snapshot.warnings:
                results.append(
                    CheckResult(
                        "UEDi snapshot",
                        "warn",
                        f"{len(snapshot.courses)} course(s), {len(snapshot.warnings)} warning(s)",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        "UEDi snapshot",
                        "ok",
                        f"{len(snapshot.courses)} course(s), synced {hours} h ago",
                    )
                )

    # 4. Obsidian vault.
    try:
        vault = NotesStore(config_dir, data_dir).vault
        if vault.is_dir():
            results.append(CheckResult("Obsidian vault", "ok", str(vault)))
        else:
            results.append(
                CheckResult(
                    "Obsidian vault",
                    "warn",
                    f"Folder does not exist yet: {vault}",
                )
            )
    except PonkiError as exc:
        results.append(CheckResult("Obsidian vault", "fail", str(exc)))

    # 5. Local isolated agents (never invokes any model).
    agent_status = await check_agents(AgentPaths(config_dir, data_dir))
    ready_agents = [name for name, problem in agent_status.items() if problem is None]
    if ready_agents:
        results.append(
            CheckResult("Local agents", "ok", "Ready: " + ", ".join(sorted(ready_agents)))
        )
    else:
        details = "; ".join(f"{name}: {problem}" for name, problem in sorted(agent_status.items()))
        results.append(CheckResult("Local agents", "warn", details or "No agents configured"))

    # 6. Host CLI dependencies.
    missing_bins = [f"{name} ({why})" for name, why in _OPTIONAL_BINARIES if which(name) is None]
    if missing_bins:
        results.append(CheckResult("Host binaries", "warn", "Missing: " + "; ".join(missing_bins)))
    else:
        results.append(CheckResult("Host binaries", "ok", "All optional tools available"))

    # 7. Irreplaceable local data size.
    files = _collect_backup_files(data_dir)
    total = sum(size for _, _, size in files)
    results.append(
        CheckResult(
            "Local data",
            "ok" if files else "warn",
            f"{len(files)} file(s), {_human_bytes(total)} under {data_dir}",
        )
    )
    return results


def _human_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


# ---------------------------------------------------------------- ponki backup


def _safe_relpath(raw: str) -> Path | None:
    if not raw or raw.startswith("/") or "\\" in raw:
        return None
    path = Path(raw)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        return None
    return path


def _collect_backup_files(data_dir: Path) -> list[tuple[Path, str, int]]:
    """Collect regular files inside data_dir, skipping symlinks and transient run logs."""
    if not data_dir.is_dir():
        return []
    root = data_dir.resolve()
    found: list[tuple[Path, str, int]] = []
    for path in sorted(data_dir.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                continue
            rel = path.relative_to(data_dir)
        except (OSError, ValueError):
            continue
        if rel.parts and rel.parts[0] in _EXCLUDED_TOP_DIRS:
            continue
        if len(rel.parts) >= 2 and rel.parts[0] == "agents" and rel.parts[1] in _EXCLUDED_TOP_DIRS:
            continue
        if path.name.endswith((".tmp", ".ponki-tmp")):
            continue
        found.append((resolved, rel.as_posix(), resolved.stat().st_size))
    return found


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def create_backup(data_dir: Path, output: Path, *, now: datetime | None = None) -> BackupSummary:
    """Create a 0600 tar.gz archive of data_dir with a SHA-256 manifest. Never includes secrets."""
    current = (now or datetime.now(UTC)).isoformat()
    files = _collect_backup_files(data_dir)
    entries = [
        BackupFileEntry(path=rel, size=size, sha256=_sha256_file(real)) for real, rel, size in files
    ]
    manifest = {
        "version": BACKUP_FORMAT_VERSION,
        "created_at": current,
        "files": [{"path": e.path, "size": e.size, "sha256": e.sha256} for e in entries],
    }
    manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")

    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.name}.ponki-tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as raw_fh, tarfile.open(fileobj=raw_fh, mode="w:gz") as tar:
            info = tarfile.TarInfo(name="manifest.json")
            info.size = len(manifest_bytes)
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(manifest_bytes))
            for real, rel, _size in files:
                member = tar.gettarinfo(real, arcname=f"data/{rel}")
                member.mode = 0o600
                member.uid = 0
                member.gid = 0
                member.uname = ""
                member.gname = ""
                with real.open("rb") as src:
                    tar.addfile(member, src)
        tmp.replace(output)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    return BackupSummary(
        archive=output,
        created_at=current,
        file_count=len(entries),
        total_bytes=sum(e.size for e in entries),
    )


def verify_backup(archive: Path) -> BackupVerification:
    """Verify archive structure, path safety and every file's SHA-256 against manifest.json."""
    if not archive.is_file():
        return BackupVerification(False, None, 0, 0, (f"archive not found: {archive}",))
    problems: list[str] = []
    created_at: str | None = None
    expected: dict[str, tuple[int, str]] = {}
    seen_data: set[str] = set()
    total_bytes = 0

    try:
        with tarfile.open(archive, mode="r:gz") as tar:
            members = tar.getmembers()
            by_name: dict[str, tarfile.TarInfo] = {}
            for member in members:
                if not member.isfile():
                    problems.append(f"non-regular member rejected: {member.name}")
                    continue
                if member.name in by_name:
                    problems.append(f"duplicate member: {member.name}")
                    continue
                by_name[member.name] = member

            manifest_member = by_name.get("manifest.json")
            if manifest_member is None:
                return BackupVerification(False, None, 0, 0, ("manifest.json is missing",))
            extracted = tar.extractfile(manifest_member)
            if extracted is None:
                return BackupVerification(False, None, 0, 0, ("manifest.json is unreadable",))
            manifest = json.loads(extracted.read().decode("utf-8"))
            if manifest.get("version") != BACKUP_FORMAT_VERSION or not isinstance(
                manifest.get("files"), list
            ):
                return BackupVerification(False, None, 0, 0, ("unsupported manifest format",))
            created_at = str(manifest.get("created_at") or "")

            for item in manifest["files"]:
                rel = str(item.get("path", ""))
                if _safe_relpath(rel) is None:
                    problems.append(f"unsafe manifest path: {rel!r}")
                    continue
                expected[rel] = (int(item["size"]), str(item["sha256"]))

            for name, member in by_name.items():
                if name == "manifest.json":
                    continue
                if not name.startswith("data/"):
                    problems.append(f"unexpected archive entry: {name}")
                    continue
                rel = name.removeprefix("data/")
                if _safe_relpath(rel) is None:
                    problems.append(f"unsafe archive path: {name!r}")
                    continue
                if rel not in expected:
                    problems.append(f"unlisted file in archive: {rel}")
                    continue
                seen_data.add(rel)
                exp_size, exp_sha = expected[rel]
                fh = tar.extractfile(member)
                if fh is None:
                    problems.append(f"unreadable member: {rel}")
                    continue
                digest = hashlib.sha256()
                actual_size = 0
                while chunk := fh.read(65536):
                    actual_size += len(chunk)
                    digest.update(chunk)
                total_bytes += actual_size
                if actual_size != exp_size or digest.hexdigest() != exp_sha:
                    problems.append(f"checksum mismatch: {rel}")

            for missing in sorted(set(expected) - seen_data):
                problems.append(f"missing file from archive: {missing}")
    except (OSError, tarfile.TarError, ValueError, KeyError, TypeError) as exc:
        return BackupVerification(False, None, 0, 0, (f"invalid archive: {exc}",))

    return BackupVerification(
        ok=not problems,
        created_at=created_at,
        file_count=len(expected),
        total_bytes=total_bytes,
        problems=tuple(problems),
    )


def restore_backup(
    archive: Path, target_data_dir: Path, *, overwrite: bool = False
) -> BackupVerification:
    """Verify then safely extract a backup into target_data_dir (0700 dirs, 0600 files)."""
    check = verify_backup(archive)
    if not check.ok:
        raise ConfigurationError("backup verification failed: " + "; ".join(check.problems))
    if target_data_dir.exists() and any(target_data_dir.iterdir()) and not overwrite:
        raise ConfigurationError(
            f"{target_data_dir} is not empty; pass --overwrite after stopping PonkiOS services"
        )
    target_data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = target_data_dir.resolve()
    with tarfile.open(archive, mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.name.startswith("data/"):
                continue
            rel = _safe_relpath(member.name.removeprefix("data/"))
            if rel is None:
                raise ConfigurationError(f"unsafe path in archive: {member.name!r}")
            dest = target_data_dir / rel
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not dest.parent.resolve().is_relative_to(root):
                raise ConfigurationError(f"path escapes target directory: {rel}")
            fh = tar.extractfile(member)
            if fh is None:
                continue
            tmp = dest.with_name(f".{dest.name[:80]}.ponki-tmp")
            tmp.unlink(missing_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out_fh:
                shutil.copyfileobj(fh, out_fh)
            tmp.replace(dest)
    return check
