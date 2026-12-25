"""How each teacher leaves work: phrases learned after a class and used live in the next (ADR-0035).

The AI call that already looks for dates proposes them; the script here keeps only what the
teacher really said and does not say all the time. Listening with them uses no AI.
"""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from ponki_worker.academic.session import write_private
from ponki_worker.classes.transcript import TEACHER, Transcript
from ponki_worker.errors import ConfigurationError
from ponki_worker.telegram import Fmt, clean_course_name

MAX_PROPOSED = 12
MAX_PER_COURSE = 40
MAX_TIMES = 4  # said more often than this in one class: a filler, not an announcement
# Words that say nothing alone: a phrase needs at least one other.
_EMPTY = frozenset(
    [
        "a",
        "al",
        "ahi",
        "algo",
        "asi",
        "aqui",
        "bien",
        "bueno",
        "como",
        "con",
        "cuando",
        "de",
        "del",
        "el",
        "ella",
        "en",
        "entonces",
        "es",
        "eso",
        "esta",
        "este",
        "esto",
        "ha",
        "hay",
        "la",
        "las",
        "le",
        "les",
        "lo",
        "los",
        "mas",
        "me",
        "mi",
        "muy",
        "no",
        "nos",
        "o",
        "para",
        "pero",
        "por",
        "porque",
        "pues",
        "que",
        "se",
        "si",
        "sin",
        "son",
        "su",
        "tambien",
        "te",
        "tienen",
        "un",
        "una",
        "vamos",
        "van",
        "y",
        "ya",
        "yo",
        "ustedes",
        "ok",
        "okay",
        "verdad",
    ]
)


def fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return " ".join(re.findall(r"[a-z0-9]+", plain))


class Phrase(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str
    classes: int = 1
    last: date


class _Saved(BaseModel):
    model_config = ConfigDict(extra="ignore")

    courses: dict[str, list[Phrase]] = {}
    removed: dict[str, list[str]] = {}  # the owner said no: never learned again


def pattern(phrases: Sequence[str]) -> re.Pattern[str] | None:
    """Matches text prepared with ``fold``."""
    if not phrases:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(p) for p in phrases) + r")\b")


def useful(proposed: Sequence[object], transcript: Transcript) -> list[str]:
    """Phrases of two to six words the teacher said, but not all the time."""
    said = " | ".join(fold(c.text) for c in transcript.cues if c.speaker == TEACHER)
    kept: list[str] = []
    for value in proposed[:MAX_PROPOSED]:
        if not isinstance(value, str) or len(value) > 80:
            continue
        text = fold(value)
        words = text.split()
        if (
            2 <= len(words) <= 6
            and any(len(w) > 2 and w not in _EMPTY and not w.isdigit() for w in words)
            and text not in kept
            and 1 <= len(re.findall(rf"\b{re.escape(text)}\b", said)) <= MAX_TIMES
        ):
            kept.append(text)
    return kept


class PhraseStore:
    """``data/classes/phrases.json`` (0600)."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "classes" / "phrases.json"

    @staticmethod
    def key(title: str) -> str:
        from ponki_worker.classes.notices import course_of

        return fold(clean_course_name(course_of(title)))

    def _load(self) -> _Saved:
        try:
            return _Saved.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _Saved()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable; delete it") from None

    def _save(self, saved: _Saved) -> None:
        write_private(self.path, saved.model_dump_json(indent=2))

    def of(self, title: str) -> list[str]:
        return [p.text for p in self._load().courses.get(self.key(title), [])]

    def learn(self, title: str, phrases: Sequence[str], day: date) -> None:
        if not phrases:
            return
        saved, key = self._load(), self.key(title)
        known = {p.text: p for p in saved.courses.get(key, [])}
        for text in phrases:
            if text in saved.removed.get(key, []):
                continue
            old = known.get(text)
            if old is None:
                known[text] = Phrase(text=text, last=day)
            elif old.last != day:  # the live class and its recording count once
                known[text] = old.model_copy(update={"classes": old.classes + 1, "last": day})
        # The ones repeated in more classes stay; then the most recent.
        ordered = sorted(known.values(), key=lambda p: (p.classes, p.last), reverse=True)
        saved.courses[key] = ordered[:MAX_PER_COURSE]
        self._save(saved)

    def command(self, text: str, *, html: bool) -> str:
        fmt = Fmt(html=html)
        saved = self._load()
        listed = [(key, p) for key in sorted(saved.courses) for p in saved.courses[key]]
        args = " ".join(text.split()[1:])
        if args:
            found = re.fullmatch(r"quitar (\d{1,5})", args)
            if not found or not 1 <= int(found[1]) <= len(listed):
                return "Usa /frases para verlas o /frases quitar N."
            key, phrase = listed[int(found[1]) - 1]
            saved.courses[key].remove(phrase)
            saved.removed.setdefault(key, []).append(phrase.text)
            self._save(saved)
            return f"Listo, ya no avisaré por «{fmt.esc(phrase.text)}»."
        if not listed:
            return (
                "Aún no aprendo frases de tus catedráticos. Las tomo al terminar cada clase, "
                "cuando busco fechas."
            )
        lines, last = [fmt.b("🗣 Frases con las que tus catedráticos dejan algo")], ""
        for number, (key, phrase) in enumerate(listed, 1):
            if key != last:
                lines.append(f"\n{fmt.b(key.upper())}")
                last = key
            noun = "clase" if phrase.classes == 1 else "clases"
            lines.append(f"{number}. {fmt.esc(phrase.text)} · {phrase.classes} {noun}")
        lines.append("\nPara quitar una: /frases quitar N")
        return "\n".join(lines)
