"""Read-only access to recordings shared with the owner on Google Drive, through rclone.

rclone keeps the Google session in ``<config>/rclone.conf`` (0600), made by the owner with
``rclone config create usac drive scope=drive.readonly``. PonkiOS never reads the token: it
only checks that the remote is read-only and runs a closed set of rclone commands.
"""

import configparser
import json
import os
import stat
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_worker.errors import ConfigurationError

REMOTE = "usac"
CONFIG_FILE = "rclone.conf"
MAX_VIDEO_BYTES = 4 * 1024**3
LIST_TIMEOUT = 300
DOWNLOAD_TIMEOUT = 3600


class DriveFile(BaseModel):
    id: str
    name: str
    mime: str
    size: int
    modified: AwareDatetime


@dataclass(frozen=True)
class Rclone:
    config: Path
    binary: str = "rclone"

    @classmethod
    def for_config_dir(cls, config_dir: Path) -> "Rclone":
        return cls(config_dir / CONFIG_FILE)

    def check(self) -> None:
        """The remote exists, is private and can only read."""
        try:
            mode = self.config.stat().st_mode
        except FileNotFoundError:
            raise ConfigurationError(
                f"no Drive access; run: rclone config create {REMOTE} drive "
                f"scope=drive.readonly --config {self.config}"
            ) from None
        if stat.S_IMODE(mode) & 0o077:
            raise ConfigurationError(f"{self.config} must be private: chmod 600 {self.config}")
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(self.config, encoding="utf-8")
        except (OSError, configparser.Error):
            raise ConfigurationError(f"{self.config} is unreadable") from None
        if not parser.has_section(REMOTE) or parser.get(REMOTE, "type", fallback="") != "drive":
            raise ConfigurationError(f"{self.config} has no Drive remote named {REMOTE!r}")
        if parser.get(REMOTE, "scope", fallback="") != "drive.readonly":
            raise ConfigurationError(f"the {REMOTE!r} remote must use scope=drive.readonly")

    def _run(self, args: list[str], timeout: int) -> str:
        self.check()
        command = [self.binary, *args, "--config", str(self.config), "--log-level", "ERROR"]
        try:
            done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                command,
                capture_output=True,
                timeout=timeout,
                check=False,
                env=os.environ | {"RCLONE_CONFIG": str(self.config)},
            )
        except FileNotFoundError:
            raise ConfigurationError(
                "rclone not found; install it: sudo dnf install rclone"
            ) from None
        except subprocess.TimeoutExpired:
            raise ConfigurationError("Drive did not answer in time") from None
        error = done.stderr.decode("utf-8", "replace")
        if done.returncode != 0:
            raise ConfigurationError(_explain(error))
        return done.stdout.decode("utf-8", "replace")

    def shared(self) -> list[DriveFile]:
        """Files shared directly with the owner (not the contents of shared folders)."""
        raw = self._run(
            ["lsjson", f"{REMOTE}:", "--drive-shared-with-me", "--files-only"], LIST_TIMEOUT
        )
        try:
            items = json.loads(raw)
            return [
                DriveFile(
                    id=i["ID"],
                    name=i["Name"],
                    mime=i.get("MimeType", ""),
                    size=int(i.get("Size", -1)),
                    modified=datetime.fromisoformat(i["ModTime"]),
                )
                for i in items
                if isinstance(i, dict)
            ]
        except (ValueError, KeyError, TypeError, ValidationError):
            raise ConfigurationError("rclone gave an unexpected listing") from None

    def download(self, item: DriveFile, directory: Path) -> Path:
        if item.size > MAX_VIDEO_BYTES:
            raise ConfigurationError(f"{item.name}: larger than {MAX_VIDEO_BYTES >> 30} GiB")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        before = set(directory.iterdir())
        self._run(["backend", "copyid", f"{REMOTE}:", item.id, f"{directory}/"], DOWNLOAD_TIMEOUT)
        new = [p for p in directory.iterdir() if p not in before and p.is_file()]
        if len(new) != 1:
            raise ConfigurationError("the download did not produce one file")
        return new[0]


def _explain(error: str) -> str:
    if "cannotDownloadFile" in error:
        return "whoever shared it disabled downloads; PonkiOS does not bypass that"
    if "invalid_grant" in error or "empty token" in error or "token expired" in error:
        return f"the Drive session expired; run: rclone config reconnect {REMOTE}:"
    if "insufficientPermissions" in error or "403" in error:
        return "Drive refused access to this file"
    last = [line for line in error.splitlines() if line.strip()][-1:] or ["unknown error"]
    return f"rclone failed: {last[0][-200:]}"
