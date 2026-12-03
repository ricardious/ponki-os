"""Moodle token obtained by the owner in their own browser (SSO, MFA and all).

Uses the official mobile launch flow (``admin/tool/mobile/launch.php``): PonkiOS never sees the
password. The token grants what the owner can do in Moodle, so it is kept 0600 and never leaves
this PC except towards the site that issued it.
"""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
from pathlib import Path
from urllib.parse import unquote, urlencode

from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from ponki_worker.errors import ConfigurationError

SERVICE = "moodle_mobile_app"
_LINK = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://token=(\S+)")
_TOKEN = re.compile(r"[A-Za-z0-9]{32,128}")


class AcademicSession(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    site: str
    user_id: int
    token: SecretStr


def new_passport() -> str:
    return secrets.token_hex(16)


def login_url(site: str, passport: str) -> str:
    # ``confirmed=1`` makes Moodle render the launch link instead of only redirecting to it.
    query = urlencode({"service": SERVICE, "passport": passport, "confirmed": 1})
    return f"{site}/admin/tool/mobile/launch.php?{query}"


def parse_launch_link(link: str, *, site: str, passport: str) -> SecretStr:
    """Extract the token, checking that the link answers this very login."""
    invalid = ConfigurationError("that is not the launch link of this login; start again")
    match = _LINK.fullmatch(unquote(link.strip()))
    if match is None:
        raise invalid
    encoded = match[1]
    if len(encoded) % 4 == 1:  # some browsers append a slash
        encoded = encoded.removesuffix("/")
    try:
        parts = base64.b64decode(encoded, validate=True).decode("ascii").split(":::")
    except (binascii.Error, UnicodeDecodeError):
        raise invalid from None
    # MD5 is Moodle's own format for this check, not a choice made here.
    expected = hashlib.md5(f"{site}{passport}".encode(), usedforsecurity=False).hexdigest()
    if len(parts) < 2 or not hmac.compare_digest(parts[0], expected):
        raise invalid
    if not _TOKEN.fullmatch(parts[1]):
        raise invalid
    return SecretStr(parts[1])  # the private token (parts[2]) is deliberately dropped


def write_private(path: Path, data: str) -> None:
    """Atomic replace with mode 0600 in a 0700 directory."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)


class SessionStore:
    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "academic" / "session.json"

    def load(self) -> AcademicSession:
        try:
            mode = self.path.stat().st_mode
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise ConfigurationError("no academic session; run: ponki academic login") from None
        except OSError:
            raise ConfigurationError(f"cannot read {self.path}") from None
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ConfigurationError(f"{self.path} is accessible by other users; chmod 600 it")
        try:
            return AcademicSession.model_validate_json(raw)
        except ValidationError:
            raise ConfigurationError(f"{self.path} is invalid; log in again") from None

    def save(self, session: AcademicSession) -> None:
        data = session.model_dump(mode="json")  # masks the token
        data["token"] = session.token.get_secret_value()
        write_private(self.path, json.dumps(data, indent=2))

    def delete(self) -> bool:
        existed = self.path.exists()
        self.path.unlink(missing_ok=True)
        return existed
