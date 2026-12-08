"""Moodle quiz URL detection, identifier extraction, SSRF validation & target matching.

Pure Python + Pydantic (Pyodide-safe). Shared by FastAPI control plane, local Worker,
CLI, and Telegram integration so URL parsing and domain authorization rules stay identical.
"""

import ipaddress
import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Literal, Protocol
from urllib.parse import parse_qs, urlencode, urlparse

from ponki_contracts.common import ResponseModel

LOCAL_HTTP_HOSTS = frozenset({"127.0.0.1", "localhost"})
_POSITIVE_INT = re.compile(r"^[1-9][0-9]{0,11}$")
_NONNEG_INT = re.compile(r"^[0-9]{1,6}$")
_MOODLE_QUIZ_PATH = re.compile(
    r"^(?P<prefix>.*?)/mod/quiz/(?P<kind>view|attempt|summary|review|startattempt)\.php$",
    re.IGNORECASE,
)
_URL_IN_TEXT = re.compile(
    r"https?://[^\s<>\"'`]+/mod/quiz/(?:view|attempt|summary|review|startattempt)\.php(?:\?[^\s<>\"'`]*)?",
    re.IGNORECASE,
)
_TRAILING_PUNCT = ".,;:!?)]}>'\""


class MoodleUrlError(ValueError):
    """Raised when a Moodle URL is malformed, unsupported, or fails SSRF/domain checks."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class MoodleQuizPageKind(StrEnum):
    VIEW = "view"
    ATTEMPT = "attempt"
    SUMMARY = "summary"
    REVIEW = "review"
    STARTATTEMPT = "startattempt"


class ParsedMoodleQuizUrl(ResponseModel):
    """Validated identifiers extracted from an authorized Moodle quiz link."""

    normalized_url: str
    scheme: Literal["http", "https"]
    host: str
    port: int | None = None
    base_path: str = ""
    page_kind: MoodleQuizPageKind
    quiz_id: str | None = None
    quiz_id_param: Literal["id", "cmid", "q"] | None = None
    attempt_id: str | None = None
    page: int | None = None

    @property
    def origin(self) -> str:
        default_port = 443 if self.scheme == "https" else 80
        port_part = f":{self.port}" if self.port and self.port != default_port else ""
        return f"{self.scheme}://{self.host}{port_part}"

    @property
    def inferred_base_url(self) -> str:
        return f"{self.origin}{self.base_path}".rstrip("/")


class TargetMatchCandidate(Protocol):
    slug: str
    base_url: str
    allowed_hosts: Sequence[str]
    enabled: bool


def is_blocked_ssrf_ip(host: str, *, allow_local: bool = False) -> bool:
    """Return True when ``host`` is an IP literal targeting private/internal/metadata space."""
    cleaned = host.strip("[]").lower()
    if allow_local and cleaned in LOCAL_HTTP_HOSTS:
        return False
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def extract_moodle_urls(text: str) -> list[str]:
    """Detect Moodle quiz URLs inside free-form user messages (Telegram, CLI, dashboard)."""
    found: list[str] = []
    for match in _URL_IN_TEXT.finditer(text):
        cleaned = match.group(0).rstrip(_TRAILING_PUNCT)
        if cleaned and cleaned not in found:
            found.append(cleaned)
    return found


def _first_valid(qs: dict[str, list[str]], key: str, pattern: re.Pattern[str]) -> str | None:
    vals = qs.get(key)
    if not vals:
        return None
    raw = vals[0].strip()
    if not raw:
        return None
    if not pattern.match(raw):
        raise MoodleUrlError("invalid_identifier", f"invalid Moodle parameter {key!r}: {raw!r}")
    return raw


def parse_moodle_quiz_url(url: str) -> ParsedMoodleQuizUrl:
    """Parse and security-validate a Moodle quiz URL (view, attempt, summary, review)."""
    raw = url.strip().rstrip(_TRAILING_PUNCT)
    if not raw or any(ord(ch) < 32 or ch.isspace() for ch in raw):
        raise MoodleUrlError(
            "invalid_url", "Moodle URL must not contain whitespace or control chars"
        )

    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise MoodleUrlError("invalid_scheme", f"unsupported URL scheme {scheme!r}; use https://")
    if parsed.username or parsed.password:
        raise MoodleUrlError("embedded_credentials", "embedded credentials in URL are not allowed")

    host = (parsed.hostname or "").lower()
    if not host:
        raise MoodleUrlError("missing_host", "Moodle URL is missing a hostname")
    if scheme == "http" and host not in LOCAL_HTTP_HOSTS:
        raise MoodleUrlError(
            "insecure_scheme",
            f"plain HTTP is only permitted for localhost/127.0.0.1 labs, not {host!r}",
        )
    if is_blocked_ssrf_ip(host, allow_local=True):
        raise MoodleUrlError("ssrf_blocked", f"private/internal IP destination blocked: {host}")

    try:
        port = parsed.port
    except ValueError as exc:
        raise MoodleUrlError("invalid_port", "invalid port in Moodle URL") from exc

    path_match = _MOODLE_QUIZ_PATH.match(parsed.path or "")
    if not path_match:
        raise MoodleUrlError(
            "not_moodle_quiz",
            "URL is not a Moodle quiz endpoint (/mod/quiz/view|attempt|summary|review.php)",
        )
    prefix = (path_match.group("prefix") or "").rstrip("/")
    kind = MoodleQuizPageKind(path_match.group("kind").lower())

    qs = parse_qs(parsed.query, keep_blank_values=False)
    quiz_id: str | None = None
    quiz_id_param: Literal["id", "cmid", "q"] | None = None
    for param in ("cmid", "id", "q"):
        val = _first_valid(qs, param, _POSITIVE_INT)
        if val is not None:
            quiz_id = val
            quiz_id_param = param  # type: ignore[assignment]
            break

    attempt_id = _first_valid(qs, "attempt", _POSITIVE_INT)
    page_raw = _first_valid(qs, "page", _NONNEG_INT)
    page = int(page_raw) if page_raw is not None else None

    if kind in (MoodleQuizPageKind.VIEW, MoodleQuizPageKind.STARTATTEMPT) and quiz_id is None:
        raise MoodleUrlError(
            "missing_quiz_id",
            f"Moodle {kind.value}.php URL must include a numeric id, cmid, or q parameter",
        )
    if (
        kind in (MoodleQuizPageKind.ATTEMPT, MoodleQuizPageKind.SUMMARY, MoodleQuizPageKind.REVIEW)
        and attempt_id is None
        and quiz_id is None
    ):
        raise MoodleUrlError(
            "missing_identifiers",
            f"Moodle {kind.value}.php URL must include a numeric attempt or cmid parameter",
        )

    canonical_params: list[tuple[str, str]] = []
    if attempt_id is not None:
        canonical_params.append(("attempt", attempt_id))
    if quiz_id is not None and quiz_id_param is not None:
        canonical_params.append((quiz_id_param, quiz_id))
    if page is not None:
        canonical_params.append(("page", str(page)))

    default_port = 443 if scheme == "https" else 80
    port_part = f":{port}" if port and port != default_port else ""
    query_str = urlencode(canonical_params)
    normalized_url = f"{scheme}://{host}{port_part}{prefix}/mod/quiz/{kind.value}.php" + (
        f"?{query_str}" if query_str else ""
    )

    return ParsedMoodleQuizUrl(
        normalized_url=normalized_url,
        scheme=scheme,  # type: ignore[arg-type]
        host=host,
        port=port,
        base_path=prefix,
        page_kind=kind,
        quiz_id=quiz_id,
        quiz_id_param=quiz_id_param,
        attempt_id=attempt_id,
        page=page,
    )


def _normalized_port(scheme: str, port: int | None) -> int:
    if port is not None:
        return port
    return 443 if scheme == "https" else 80


def match_registered_targets[T: TargetMatchCandidate](
    parsed: ParsedMoodleQuizUrl,
    targets: Sequence[T],
) -> tuple[list[T], list[T]]:
    """Return all registered targets tied at the most specific match for ``parsed``.

    Supports multiple Moodle instances (host + longest base path) and multiple accounts
    registered for the same Moodle instance/domain.
    """
    enabled_scored: list[tuple[int, int, T]] = []
    disabled_scored: list[tuple[int, int, T]] = []

    url_port = _normalized_port(parsed.scheme, parsed.port)
    url_path = parsed.base_path.rstrip("/")

    for target in targets:
        tp = urlparse(target.base_url)
        t_scheme = tp.scheme.lower()
        t_host = (tp.hostname or "").lower()
        t_port = _normalized_port(t_scheme, tp.port)
        t_path = (tp.path or "").rstrip("/")

        # Never downgrade an https target to an http URL.
        if t_scheme == "https" and parsed.scheme != "https":
            continue

        allowed_hosts = {h.lower() for h in target.allowed_hosts if h}
        if t_host:
            allowed_hosts.add(t_host)
        if parsed.host not in allowed_hosts:
            continue

        exact_host = 1 if parsed.host == t_host else 0
        if exact_host and url_port != t_port:
            continue

        if t_path and url_path != t_path and not url_path.startswith(f"{t_path}/"):
            continue
        score = (exact_host, len(t_path))
        if target.enabled:
            enabled_scored.append((*score, target))
        else:
            disabled_scored.append((*score, target))

    def _top_tier(scored: list[tuple[int, int, T]]) -> list[T]:
        if not scored:
            return []
        best_score = max((s[0], s[1]) for s in scored)
        winners = [item[2] for item in scored if (item[0], item[1]) == best_score]
        winners.sort(key=lambda t: (not bool(getattr(t, "is_default", False)), t.slug))
        return winners

    return _top_tier(enabled_scored), _top_tier(disabled_scored)


def select_target_for_url[T: TargetMatchCandidate](
    parsed: ParsedMoodleQuizUrl,
    targets: Sequence[T],
    *,
    preferred_slug: str | None = None,
) -> tuple[T | None, list[T], list[T]]:
    """Select an unambiguous target for ``parsed`` or report multi-account ambiguity.

    Returns ``(selected, enabled_candidates, disabled_candidates)``.
    When multiple enabled accounts match the same domain/path:
    - picks ``preferred_slug`` if it is among the candidates;
    - else picks the unique candidate marked ``is_default=True``;
    - else returns ``selected=None`` with ``len(enabled_candidates) > 1`` so the caller
      prompts the user to pick an account.
    """
    enabled, disabled = match_registered_targets(parsed, targets)
    if not enabled:
        return None, [], disabled
    if len(enabled) == 1:
        return enabled[0], enabled, disabled
    if preferred_slug:
        for cand in enabled:
            if cand.slug == preferred_slug:
                return cand, enabled, disabled
    defaults = [cand for cand in enabled if bool(getattr(cand, "is_default", False))]
    if len(defaults) == 1:
        return defaults[0], enabled, disabled
    return None, enabled, disabled


def match_registered_target[T: TargetMatchCandidate](
    parsed: ParsedMoodleQuizUrl,
    targets: Sequence[T],
    *,
    preferred_slug: str | None = None,
) -> tuple[T | None, T | None]:
    """Backwards-compatible single-target resolver returning ``(enabled, disabled)``."""
    selected, enabled, disabled = select_target_for_url(
        parsed, targets, preferred_slug=preferred_slug
    )
    if selected is not None:
        return selected, None
    best_enabled = enabled[0] if enabled else None
    best_disabled = disabled[0] if disabled else None
    return best_enabled, best_disabled
