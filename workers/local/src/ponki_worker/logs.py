"""Structured logging with secret redaction.

Events are logged as ``log_event(logger, "job.completed", job_id=...)``. The JSON formatter
emits one object per line; the console formatter renders ``event key=value`` through Rich.
Both apply :func:`redact` so tokens, lease tokens and Authorization headers never reach a
log sink, even if a caller passes them by mistake. Job payloads are never logged; only
their size.
"""

import json
import logging
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

REDACTED = "[REDACTED]"
_SENSITIVE_KEY_PARTS = ("token", "secret", "password", "authorization", "cookie", "pepper")
_TOKEN_RE = re.compile(r"\b(pka|pkw)_[A-Za-z0-9_\-]{8,}")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+")

LogFormat = Literal["json", "console"]


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def redact_text(text: str) -> str:
    return _BEARER_RE.sub("Bearer " + REDACTED, _TOKEN_RE.sub(REDACTED, text))


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Return a JSON-friendly copy of ``value`` with secrets removed."""
    if _depth > 8:
        return "..."
    if isinstance(value, Mapping):
        return {
            str(k): REDACTED if _is_sensitive_key(str(k)) else redact(v, _depth=_depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact(v, _depth=_depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(str(value))


def log_event(logger: logging.Logger, level: int, event: str, **fields: Any) -> None:
    logger.log(level, event, extra={"ponki_fields": fields})


def _record_fields(record: logging.LogRecord) -> dict[str, Any]:
    fields = getattr(record, "ponki_fields", None)
    return redact(fields) if isinstance(fields, Mapping) else {}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": redact_text(record.getMessage()),
        }
        entry.update(_record_fields(record))
        if record.exc_info and record.exc_info[0] is not None:
            # Only the exception type: messages/tracebacks may embed untrusted data.
            entry["exc_type"] = record.exc_info[0].__name__
        return json.dumps(entry, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        parts = [redact_text(record.getMessage())]
        parts.extend(f"{k}={v}" for k, v in _record_fields(record).items())
        return " ".join(parts)


class RedactingFilter(logging.Filter):
    """Defense in depth for third-party records that bypass our formatters' fields."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        if record.args:
            record.args = (
                tuple(redact(a) for a in record.args)
                if isinstance(record.args, tuple)
                else redact(record.args)
            )
        return True


def configure_logging(fmt: LogFormat = "json", level: str = "INFO") -> None:
    """Install a single redacting handler on the ``ponki_worker`` logger tree."""
    handler: logging.Handler
    if fmt == "console":
        from rich.logging import RichHandler

        handler = RichHandler(show_path=False, markup=False, rich_tracebacks=False)
        handler.setFormatter(ConsoleFormatter())
    else:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())

    root = logging.getLogger("ponki_worker")
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    root.propagate = False
    # HTTPX/httpcore debug output can include request details; keep them quiet.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
