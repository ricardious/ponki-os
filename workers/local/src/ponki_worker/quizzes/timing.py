"""Moodle attempt windows, separate from the owner's local execution cap."""

from datetime import datetime, timedelta

BUFFER = timedelta(minutes=5)


def start_time(opening: datetime | None, closing: datetime, seconds: int, minimum: int) -> datetime:
    lead = timedelta(minutes=minimum)
    if seconds > 0:
        lead = max(lead, timedelta(seconds=seconds) + BUFFER)
    start = closing - lead
    return max(start, opening) if opening else start


def duration(seconds: int) -> str:
    if not seconds:
        return "sin límite indicado"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min" + (f" {rest} s" if rest else "")


def warning(now: datetime, opening: datetime | None, closing: datetime, seconds: int) -> str:
    remaining = int((closing - max(now, opening or now)).total_seconds())
    if seconds and 0 < remaining < seconds:
        return f"⚠️ Solo quedan {duration(remaining)} hasta el cierre."
    return ""
