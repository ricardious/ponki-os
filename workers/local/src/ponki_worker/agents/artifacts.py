"""Collect a finished workspace into the local artifact store. The files are untrusted."""

import hashlib
import mimetypes
import os
import re
import shutil
import stat
from pathlib import Path

from pydantic import ValidationError

from ponki_contracts.jobs import MAX_ARTIFACTS, MAX_ARTIFACTS_BYTES, ArtifactInfo

_CHUNK = 1024 * 1024
_MEDIA_TYPE = re.compile(r"^[\w.+-]+/[\w.+-]+$")


class ArtifactLimitError(Exception):
    """Too many files or bytes: nothing was stored."""


def collect(workspace: Path, destination: Path) -> tuple[list[ArtifactInfo], int]:
    """Copy regular files; return their metadata and how many entries were refused.

    Symlinks, special files and unusable names are never followed or copied. Copies lose their
    execute bit. ``destination`` appears only when every copy succeeded.
    """
    staging = destination.with_name(destination.name + ".tmp")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(mode=0o700, parents=True)
    found: list[ArtifactInfo] = []
    refused = total = 0
    try:
        for root, dirs, files in os.walk(workspace, followlinks=False):
            links = [d for d in dirs if (Path(root) / d).is_symlink()]
            refused += len(links)
            dirs[:] = sorted(d for d in dirs if d not in links)
            for filename in sorted(files):
                source = Path(root) / filename
                if not stat.S_ISREG(source.lstat().st_mode):
                    refused += 1
                    continue
                if len(found) >= MAX_ARTIFACTS:
                    raise ArtifactLimitError(f"more than {MAX_ARTIFACTS} files")
                try:
                    info = ArtifactInfo(
                        name=source.relative_to(workspace).as_posix(),
                        media_type=_media_type(filename),
                        size_bytes=0,
                        sha256="0" * 64,
                    )
                except ValidationError:
                    refused += 1
                    continue
                size, digest = _copy(source, staging / info.name, MAX_ARTIFACTS_BYTES - total)
                total += size
                found.append(info.model_copy(update={"size_bytes": size, "sha256": digest}))
        if found:
            staging.rename(destination)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return found, refused


def _media_type(filename: str) -> str:
    guess = mimetypes.guess_type(filename)[0] or ""
    return guess if _MEDIA_TYPE.match(guess) else "application/octet-stream"


def _copy(source: Path, target: Path, budget: int) -> tuple[int, str]:
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "rb") as reader, os.fdopen(out, "wb") as writer:
        while chunk := reader.read(_CHUNK):
            size += len(chunk)
            if size > budget:
                raise ArtifactLimitError("artifacts exceed the total size limit")
            digest.update(chunk)
            writer.write(chunk)
    return size, digest.hexdigest()


def verify(directory: Path, name: str, sha256: str) -> bool:
    """Whether the stored file still is the one whose hash the API holds."""
    try:
        with (directory / name).open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest() == sha256
    except OSError:
        return False
