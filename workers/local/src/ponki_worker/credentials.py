"""Local storage of the worker credential.

The worker token is written once by ``ponki worker register`` into the user's config
directory (``$PONKI_CONFIG_DIR`` or ``$XDG_CONFIG_HOME/ponki`` or ``~/.config/ponki``) with
mode 0600 inside a 0700 directory. Files readable by other users are refused, like SSH
does with private keys. The token is held as ``SecretStr`` so it never appears in reprs.
"""

import json
import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, SecretStr, ValidationError

from ponki_contracts.auth import Role, token_role
from ponki_contracts.jobs import Capability
from ponki_worker.errors import ConfigurationError

CONFIG_DIR_ENV = "PONKI_CONFIG_DIR"
CREDENTIALS_FILENAME = "worker.json"


class WorkerCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    worker_id: UUID
    name: str
    capabilities: list[Capability]
    api_url: str
    token: SecretStr
    token_expires_at: AwareDatetime

    def is_expired(self, now: datetime | None = None) -> bool:
        return self.token_expires_at <= (now or datetime.now(UTC))


def default_config_dir() -> Path:
    if explicit := os.environ.get(CONFIG_DIR_ENV):
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / "ponki"


class CredentialStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or default_config_dir()
        self.path = self.directory / CREDENTIALS_FILENAME

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> WorkerCredentials | None:
        if not self.path.exists():
            return None
        self._check_permissions()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            creds = WorkerCredentials.model_validate(data)
        except (OSError, ValueError, ValidationError):
            raise ConfigurationError(
                f"credentials file {self.path} is unreadable or invalid; register again"
            ) from None
        if token_role(creds.token.get_secret_value()) is not Role.WORKER:
            raise ConfigurationError(f"credentials file {self.path} holds a malformed token")
        return creds

    def save(self, creds: WorkerCredentials) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if sys.platform != "win32":
            self.directory.chmod(0o700)
        payload = creds.model_dump(mode="json")
        payload["token"] = creds.token.get_secret_value()
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            if sys.platform != "win32":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd = -1  # ownership transferred to the file object
                json.dump(payload, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
        finally:
            if fd != -1:
                os.close(fd)
        tmp.replace(self.path)

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)

    def _check_permissions(self) -> None:
        if sys.platform == "win32":
            return
        mode = self.path.stat().st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ConfigurationError(
                f"credentials file {self.path} is accessible by other users; "
                f"run: chmod 600 {self.path}"
            )
