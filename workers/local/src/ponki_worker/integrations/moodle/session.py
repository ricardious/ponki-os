"""Local authorized Moodle lab target & credential store (0600, never exposed to agents/API)."""

import json
import stat
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from ponki_contracts.moodle_url import (
    ParsedMoodleQuizUrl,
    parse_moodle_quiz_url,
    select_target_for_url,
)
from ponki_contracts.quizzes import (
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuizUserDefaults,
    normalize_auth_mode,
)
from ponki_worker.academic.session import SessionStore, write_private
from ponki_worker.errors import ConfigurationError
from ponki_worker.integrations.moodle.errors import MoodleTargetError
from ponki_worker.settings import validate_api_url


class MoodleLabTarget(BaseModel):
    """Authorized Moodle connection stored locally in ~/.config/ponki/quizzes/ (0600)."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_\-]*$")
    label: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=8, max_length=500)
    allowed_hosts: list[str] = Field(default_factory=list)
    allowed_login_hosts: list[str] = Field(default_factory=list)
    auth_mode: MoodleAuthMode = MoodleAuthMode.PERSISTENT_SESSION
    worker_id: str | None = None
    account_label: str | None = None
    is_default: bool = False
    connection_status: MoodleConnectionStatus = MoodleConnectionStatus.DISCONNECTED
    status_detail: str | None = None
    last_verified_at: datetime | None = None
    enabled: bool = True
    username: str | None = None
    password: SecretStr | None = None
    academic_user_id: int | None = Field(default=None, gt=0)
    rest_token: SecretStr | None = None
    cookies: dict[str, str] = Field(default_factory=dict)
    quiz_passwords: dict[str, SecretStr] = Field(default_factory=dict)
    profile_dir: str | None = None
    browser_service_url: str | None = None

    @field_validator("auth_mode", mode="before")
    @classmethod
    def _normalize_auth_mode(cls, value: object) -> object:
        return normalize_auth_mode(value)

    def effective_allowed_hosts(self) -> frozenset[str]:
        host = (urlparse(self.base_url).hostname or "").lower()
        return frozenset({h.lower() for h in [*self.allowed_hosts, host] if h})

    def effective_login_hosts(self) -> frozenset[str]:
        """Hosts where local auto-login credentials may be submitted (Moodle + explicit SSO)."""
        extra = {h.strip().lower() for h in self.allowed_login_hosts if h.strip()}
        return self.effective_allowed_hosts() | extra

    def effective_profile_dir(self, config_dir: Path) -> Path:
        if self.profile_dir:
            return Path(self.profile_dir).expanduser()
        return config_dir / "quizzes" / "profiles" / self.slug

    def quiz_password_for(self, quiz_id: str) -> str | None:
        sec = self.quiz_passwords.get(quiz_id)
        return sec.get_secret_value() if sec is not None else None

    def redacted_summary(self) -> dict[str, object]:
        """Safe metadata view — never includes passwords, cookies, quiz passwords, or tokens."""
        return {
            "slug": self.slug,
            "label": self.label,
            "account_label": self.account_label,
            "base_url": self.base_url,
            "allowed_hosts": sorted(self.effective_allowed_hosts()),
            "allowed_login_hosts": sorted(self.effective_login_hosts()),
            "auth_mode": self.auth_mode.value,
            "worker_id": self.worker_id,
            "is_default": self.is_default,
            "connection_status": self.connection_status.value,
            "status_detail": self.status_detail,
            "last_verified_at": self.last_verified_at.isoformat()
            if self.last_verified_at
            else None,
            "enabled": self.enabled,
            "has_credentials": bool(self.username and self.password),
            "has_api_token": bool(self.rest_token),
            "has_cookies": bool(self.cookies),
            "has_profile": bool(self.profile_dir),
            "quiz_password_ids": sorted(self.quiz_passwords),
        }


class MoodleTargetStore:
    """Manages authorized lab Moodle targets in ``<config_dir>/quizzes/targets.json`` (0600)."""

    def __init__(self, config_dir: Path) -> None:
        self.sessions = SessionStore(config_dir)
        self.path = config_dir / "quizzes" / "targets.json"

    def academic_target(self, slug: str, *, worker_id: str | None = None) -> MoodleLabTarget:
        """Bind an authorized site and account once, without copying credentials."""
        session = self.sessions.load()
        site = validate_api_url(session.site)
        target = MoodleLabTarget(
            slug=slug,
            label="Moodle académico",
            base_url=site,
            academic_user_id=session.user_id,
            auth_mode=MoodleAuthMode.API_TOKEN,
            worker_id=worker_id,
        )
        existing = self.get(slug)
        if existing is not None:
            if (
                not existing.enabled
                or existing.academic_user_id != session.user_id
                or existing.base_url != site
            ):
                raise MoodleTargetError("La conexión ya existe. Elige otro --slug.")
            return existing.model_copy(update={"worker_id": worker_id or existing.worker_id})
        return target

    def _read_raw(self) -> dict[str, dict[str, object]]:
        if not self.path.exists():
            return {}
        if stat.S_IMODE(self.path.stat().st_mode) & 0o077:
            raise ConfigurationError(f"{self.path} must be private: chmod 600 {self.path}")
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigurationError(f"cannot read {self.path}: {type(exc).__name__}") from None
        if not isinstance(data, dict):
            raise ConfigurationError(f"{self.path} must contain a JSON object")
        return data

    def list(self) -> list[MoodleLabTarget]:
        raw = self._read_raw()
        out: list[MoodleLabTarget] = []
        for slug, item in sorted(raw.items()):
            try:
                out.append(MoodleLabTarget.model_validate({"slug": slug, **item}))
            except ValidationError as exc:
                raise ConfigurationError(f"invalid target {slug!r} in {self.path}: {exc}") from None
        return out

    def get(self, slug: str) -> MoodleLabTarget | None:
        raw = self._read_raw()
        item = raw.get(slug)
        if item is None:
            return None
        try:
            return MoodleLabTarget.model_validate({"slug": slug, **item})
        except ValidationError as exc:
            raise ConfigurationError(f"invalid target {slug!r}: {exc}") from None

    def require_authorized(self, slug: str) -> MoodleLabTarget:
        target = self.get(slug)
        if target is None or not target.enabled:
            raise MoodleTargetError(
                f"Moodle target {slug!r} is not registered or disabled on this worker"
            )
        if target.academic_user_id is not None:
            session = self.sessions.load()
            if (
                target.auth_mode is not MoodleAuthMode.API_TOKEN
                or session.user_id != target.academic_user_id
                or validate_api_url(session.site) != target.base_url
            ):
                raise MoodleTargetError(
                    "La sesión académica no corresponde al sitio o cuenta vinculados."
                )
            return target.model_copy(update={"rest_token": session.token, "cookies": {}})
        return target

    def save(self, target: MoodleLabTarget) -> None:
        raw = self._read_raw()
        if target.is_default:
            for slug, item in raw.items():
                if (
                    slug != target.slug
                    and str(item.get("base_url") or "").rstrip("/") == target.base_url.rstrip("/")
                    and item.get("is_default")
                ):
                    item["is_default"] = False
        if target.academic_user_id is not None:
            target = target.model_copy(update={"rest_token": None, "cookies": {}})
        serialized = target.model_dump(mode="json")
        if target.password is not None:
            serialized["password"] = target.password.get_secret_value()
        if target.rest_token is not None:
            serialized["rest_token"] = target.rest_token.get_secret_value()
        if target.quiz_passwords:
            serialized["quiz_passwords"] = {
                qid: sec.get_secret_value() for qid, sec in target.quiz_passwords.items()
            }
        raw[target.slug] = serialized
        write_private(self.path, json.dumps(raw, indent=2, ensure_ascii=False))

    def delete(self, slug: str) -> bool:
        raw = self._read_raw()
        if slug not in raw:
            return False
        del raw[slug]
        write_private(self.path, json.dumps(raw, indent=2, ensure_ascii=False))
        return True

    def update_cookies(self, slug: str, cookies: dict[str, str]) -> None:
        """Persist refreshed authenticated session cookies locally (0600) for session reuse."""
        if not cookies:
            return
        existing = self.get(slug)
        if existing is None or existing.academic_user_id is not None:
            return
        merged = {**existing.cookies, **cookies}
        if merged == existing.cookies:
            return
        self.save(existing.model_copy(update={"cookies": merged}))

    def update_status(
        self,
        slug: str,
        status: MoodleConnectionStatus,
        *,
        detail: str | None = None,
        verified_at: datetime | None = None,
    ) -> MoodleLabTarget | None:
        existing = self.get(slug)
        if existing is None:
            return None
        updated = existing.model_copy(
            update={
                "connection_status": status,
                "status_detail": detail,
                "last_verified_at": verified_at
                or (
                    datetime.now(UTC)
                    if status is MoodleConnectionStatus.CONNECTED
                    else existing.last_verified_at
                ),
            }
        )
        self.save(updated)
        return updated

    def set_default(self, slug: str) -> MoodleLabTarget:
        existing = self.require_authorized(slug)
        updated = existing.model_copy(update={"is_default": True})
        self.save(updated)
        return updated

    def set_quiz_password(self, slug: str, quiz_id: str, password: SecretStr) -> MoodleLabTarget:
        existing = self.require_authorized(slug)
        updated_map = {**existing.quiz_passwords, quiz_id: password}
        updated = existing.model_copy(update={"quiz_passwords": updated_map})
        self.save(updated)
        return updated

    def set_credentials(
        self,
        slug: str,
        *,
        username: str,
        password: SecretStr,
        login_hosts: list[str] | None = None,
    ) -> MoodleLabTarget:
        """Store local auto-login credentials and optional external login hosts (mode 0600)."""
        existing = self.require_authorized(slug)
        updates: dict[str, object] = {"username": username.strip(), "password": password}
        if login_hosts is not None:
            cleaned = sorted({h.strip().lower() for h in login_hosts if h.strip()})
            updates["allowed_login_hosts"] = cleaned
        updated = existing.model_copy(update=updates)
        self.save(updated)
        return updated

    def resolve_url(
        self, url: str, *, preferred_slug: str | None = None
    ) -> tuple[ParsedMoodleQuizUrl, MoodleLabTarget]:
        """Parse a Moodle quiz URL and resolve it against locally registered authorized targets."""
        parsed = parse_moodle_quiz_url(url)
        selected, enabled_candidates, disabled_candidates = select_target_for_url(
            parsed, self.list(), preferred_slug=preferred_slug
        )
        if selected is None:
            if len(enabled_candidates) > 1:
                names = ", ".join(t.slug for t in enabled_candidates)
                raise MoodleTargetError(
                    f"multiple Moodle accounts match {parsed.host!r} ({names}); "
                    "pass --target or set a default account with "
                    "`ponki quiz targets set-default`"
                )
            if disabled_candidates:
                raise MoodleTargetError(
                    f"Moodle target {disabled_candidates[0].slug!r} ({parsed.host}) is disabled"
                )
            raise MoodleTargetError(
                f"Moodle domain {parsed.host!r} is not registered locally; "
                "run `ponki quiz targets add` first"
            )
        return parsed, selected


class LocalQuizDefaults(QuizUserDefaults):
    follow_chat: bool = True


class LocalQuizDefaultsStore:
    """Per-user local fallback defaults stored at ``<config_dir>/quizzes/defaults.json``."""

    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "quizzes" / "defaults.json"

    def load(self) -> LocalQuizDefaults:
        if not self.path.exists():
            return LocalQuizDefaults()
        if stat.S_IMODE(self.path.stat().st_mode) & 0o077:
            raise ConfigurationError(f"{self.path} must be private: chmod 600 {self.path}")
        try:
            defaults = LocalQuizDefaults.model_validate_json(self.path.read_text(encoding="utf-8"))
            if "follow_chat" not in defaults.model_fields_set and (
                defaults.provider,
                defaults.model,
            ) != ("openai", "gpt-4o-mini"):
                return defaults.model_copy(update={"follow_chat": False})
            return defaults
        except (OSError, ValidationError) as exc:
            raise ConfigurationError(f"cannot read {self.path}: {type(exc).__name__}") from None

    def save(self, defaults: QuizUserDefaults) -> None:
        # An implicit API default must not become an explicit local timer cap.
        exclude = (
            {}
            if "exam_timeout_ms" in defaults.execution.model_fields_set
            else {"execution": {"exam_timeout_ms"}}
        )
        write_private(self.path, defaults.model_dump_json(indent=2, exclude=exclude))
