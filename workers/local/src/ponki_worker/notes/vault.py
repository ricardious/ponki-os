"""Render notes and write them without ever touching what the owner changed.

Agent text is flattened to one line and stripped of everything Obsidian or its plugins could
execute, embed or follow. File names and links are decided here, never by the agent.
"""

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ponki_worker.academic.session import write_private
from ponki_worker.agents.base import clean_text
from ponki_worker.errors import ConfigurationError
from ponki_worker.notes.draft import Claim, Concept, Draft, Exercise
from ponki_worker.notes.pdf import Document

ROOT = "Universidad"
KINDS = {
    "requires": "Requiere",
    "part_of": "Es parte de",
    "causes": "Provoca",
    "contrasts_with": "Contrasta con",
}


class Entry(BaseModel):
    """One generated note, keyed by its path inside the vault."""

    content: str  # SHA-256 of what PonkiOS wrote
    source: str  # SHA-256 of the PDF
    kind: str
    title: str
    names: list[str] = []
    map: str = ""


class Ledger(BaseModel):
    notes: dict[str, Entry] = {}


class _Settings(BaseModel):
    vault: Path


@dataclass(frozen=True, slots=True)
class NoteCourse:
    id: int
    name: str

    @property
    def folder(self) -> str:
        return safe_name(re.sub(r"\s+Secci[oó]n\s+\S+\s*$", "", self.name, flags=re.IGNORECASE))

    @property
    def prefix(self) -> str:
        words = re.findall(r"\w+", self.folder)
        return "".join(w if w.isdigit() else w[0].upper() for w in words) or str(self.id)


class NotesStore:
    """Settings, ledger and raw answers live outside the vault."""

    def __init__(self, config_dir: Path, data_dir: Path) -> None:
        self._settings = config_dir / "notes.json"
        self._dir = data_dir / "notes"

    @property
    def vault(self) -> Path:
        try:
            return _Settings.model_validate_json(self._settings.read_bytes()).vault
        except FileNotFoundError:
            return Path.home() / "ponki-vault"
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self._settings} is invalid; configure again") from None

    def configure(self, vault: Path) -> None:
        write_private(self._settings, _Settings(vault=vault).model_dump_json())

    def _ledger_path(self) -> Path:
        key = hashlib.sha256(str(self.vault.resolve()).encode()).hexdigest()[:16]
        return self._dir / f"ledger-{key}.json"  # another vault starts from zero

    def ledger(self) -> Ledger:
        path = self._ledger_path()
        try:
            return Ledger.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            return Ledger()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{path} is unreadable") from None

    def save_ledger(self, ledger: Ledger) -> None:
        write_private(self._ledger_path(), ledger.model_dump_json(indent=1))

    def _answer_path(self, document: Document, practice: int) -> Path:
        suffix = f"-practice-{practice}" if practice else ""
        return self._dir / f"answer-{document.sha256}{suffix}.txt"

    def practice_rounds(self, document: Document) -> int:
        found = 0
        while self._answer_path(document, found + 1).exists():
            found += 1
        return found

    def answer(self, document: Document, practice: int = 0) -> str | None:
        """``practice`` 0 is the first build; 1, 2... the practice rounds."""
        try:
            return self._answer_path(document, practice).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def save_answer(self, document: Document, text: str, practice: int = 0) -> None:
        write_private(self._answer_path(document, practice), text)


@dataclass(slots=True)
class BuildReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    proposed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    unverified: int = 0
    verified: int = 0


# ---------------------------------------------------------------- untrusted text


def line(text: str) -> str:
    """One inert line of Markdown."""
    text = " ".join(clean_text(text).split())
    text = text.replace("`", "'").replace("%%", "% %").replace("://", ": //")
    text = re.sub(r"<(?=[A-Za-z/!?%])", "< ", text)  # HTML and Templater need it adjacent
    while "[[" in text:
        text = text.replace("[[", "[ [")
    return re.sub(r"\](?=[(\[:])", "] ", text)


def safe_name(text: str) -> str:
    text = re.sub(r'[\\/:*?"<>|#^\[\]`%]', " ", clean_text(text))
    text = " ".join(text.split()).strip(". ")
    return text.encode()[:120].decode(errors="ignore").strip() or "_"


def key(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).casefold()
    return "".join(c for c in plain if c.isalnum())


# ---------------------------------------------------------------- rendering


def render_note(properties: dict[str, object], title: str, body: list[str]) -> str:
    # JSON scalars and lists are valid YAML, so nothing can break out of the properties.
    head = [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in properties.items()]
    return "\n".join(["---", *head, "---", "", f"# {line(title)}", "", *body]).rstrip() + "\n"


def _inside(vault: Path, relative: Path) -> Path:
    target = vault / relative
    if not target.resolve().is_relative_to(vault.resolve()):
        raise ConfigurationError(f"{relative.parent} leads outside the vault")
    return target


def write_managed_note(
    vault: Path,
    ledger: Ledger,
    course: NoteCourse,
    folder: str,
    title: str,
    kind: str,
    content: str,
    report: BuildReport,
    *,
    source: str,
    map_name: str,
    names: list[str] | None = None,
) -> None:
    """Create, update or propose one note without ever overwriting owner edits."""
    base = Path(ROOT) / course.folder
    relative = base / folder / f"{title}.md"
    digest = hashlib.sha256(content.encode()).hexdigest()
    entry = ledger.notes.get(relative.as_posix())
    target = _inside(vault, relative)
    current = _digest(target)
    # A concept enriched by another PDF would lose its first source if replaced.
    same_source = entry is not None and (entry.source == source or kind == "mapa")
    if current is None and entry is not None:
        report.skipped.append(f"{title}: you moved or deleted it")
        return
    if current is None:
        _create(target, content)
        report.created.append(title)
    elif current == digest:
        return
    elif entry is not None and same_source and current == entry.content:
        _replace(target, content)
        report.updated.append(title)
    else:
        name = f"{title} (propuesta {digest[:8]}).md"
        proposal = _inside(vault, base / "Propuestas" / name)
        if _digest(proposal) is None:
            _create(proposal, content)
            report.proposed.append(title)
        return
    ledger.notes[relative.as_posix()] = Entry(
        content=digest,
        source=source,
        kind=kind,
        title=title,
        names=names or [],
        map=map_name,
    )


class _Writer:
    def __init__(
        self,
        store: NotesStore,
        course: NoteCourse,
        document: Document,
        draft: Draft,
        map_name: str,
        practice: int,
    ) -> None:
        # Rounds have their own titles, so they never replace earlier exercises or questions.
        self.round = (f"práctica {practice}",) if practice else ()
        self.vault = store.vault
        self.ledger = store.ledger()
        self.course = course
        self.document = document
        self.draft = draft
        self.map_name = safe_name(map_name)
        self.report = BuildReport()
        self.base = Path(ROOT) / course.folder
        self.source_title = self._title("Fuente", Path(document.name).stem)
        self.titles = self._existing()

    def _title(self, *parts: str) -> str:
        return safe_name(" - ".join((self.course.prefix, *parts)))

    def _existing(self) -> dict[str, str]:
        """Concept names and aliases -> note title, including notes made by the owner."""
        folder = self.base / "Conceptos"
        found = {}
        for path in sorted((self.vault / folder).glob("*.md")):
            found[key(path.stem.removeprefix(f"{self.course.prefix} - "))] = path.stem
        for name, entry in self.ledger.notes.items():
            if Path(name).parent == folder:
                found |= {key(n): entry.title for n in entry.names if key(n) not in found}
        return found

    def run(self, *, include_map: bool = True) -> BuildReport:
        planned = []
        for concept in self.draft.concepts:
            names = [concept.name, *concept.aliases]
            match = next((self.titles[key(n)] for n in names if key(n) in self.titles), None)
            title = match or self._title(concept.name)
            planned.append((concept, title))
            for name in names:
                if key(name):
                    self.titles.setdefault(key(name), title)
        seen = set()
        for concept, title in planned:
            if title in seen:
                self.report.skipped.append(f"{title}: repeated in the answer")
                continue
            seen.add(title)
            self._concept(concept, title)
        for exercise in self.draft.exercises:
            self._exercise(exercise)
        self._questions()
        self._source()
        if include_map:
            self._map()
        return self.report

    def _link(self, name: str) -> str:
        title = self.titles.get(key(name))
        return f"[[{title}]]" if title else line(name)

    def _cite(self, claim: Claim) -> tuple[str, bool]:
        found = self.document.has_quote(claim.page, claim.quote)
        if found:
            self.report.verified += 1
        else:
            self.report.unverified += 1
        where = self.document.where(claim.page)
        mark = "" if found else f" ⚠️ **cita no encontrada en {where}**"
        return f"«{line(claim.quote)}» ([[{self.source_title}]], {where}){mark}", found

    def _properties(self, kind: str, **extra: object) -> dict[str, object]:
        return {
            "tipo": kind,
            "curso": self.course.name,
            "estado": "borrador",
            "generado_por": "ponki",
            **extra,
        }

    def _concept(self, concept: Concept, title: str) -> None:
        body, checks = [], []
        for claim in concept.claims:
            cite, found = self._cite(claim)
            checks.append(found)
            body += [f"- {line(claim.text)}", f"    - {cite}"]
        if not any(checks):
            self.report.skipped.append(f"{title}: no quote could be verified")
            return
        if concept.relations:
            body += ["", "## Relaciones", ""]
            body += [
                f"- {KINDS[r.kind]} {self._link(r.concept)}: {line(r.reason)}"
                for r in concept.relations
            ]
        if concept.beyond:
            body += [
                "",
                "## Fuera de los apuntes",
                "",
                "> [!warning] Añadido por la IA, sin fuente",
            ]
            body.append(f"> {line(concept.beyond)}")
        properties = self._properties(
            "concepto",
            aliases=[line(a) for a in concept.aliases],
            verificacion="citas-encontradas" if all(checks) else "sin-verificar",
        )
        names = [concept.name, *concept.aliases]
        self._write(
            "Conceptos", title, "concepto", render_note(properties, concept.name, body), names
        )

    def _exercise(self, exercise: Exercise) -> None:
        body = [line(exercise.statement), "", "> [!tip]- Solución (generada por IA, sin comprobar)"]
        body += [f"> {n}. {line(step)}" for n, step in enumerate(exercise.steps, 1)]
        if exercise.mistakes:
            body += ["", "> [!failure]- Errores típicos"]
            body += [f"> - {line(m)}" for m in exercise.mistakes]
        if exercise.concepts:
            body += ["", "Conceptos: " + ", ".join(map(self._link, exercise.concepts))]
        body += ["", f"Basado en [[{self.source_title}]]"]
        title = self._title("Ejercicio", exercise.title, *self.round)
        content = render_note(self._properties("ejercicio"), exercise.title, body)
        self._write("Ejercicios", title, "ejercicio", content)

    def _questions(self) -> None:
        if not self.draft.questions:
            return
        body = ["Responde antes de abrir cada una.", ""]
        for q in self.draft.questions:
            body += [f"> [!question]- {line(q.question)}", f"> {line(q.text)}"]
            body += [">", f"> {self._cite(q)[0]}"]
            if q.concept:
                body += [">", f"> Concepto: {self._link(q.concept)}"]
            body.append("")
        stem = Path(self.document.name).stem
        content = render_note(self._properties("preguntas"), f"Preguntas: {stem}", body)
        self._write("Preguntas", self._title("Preguntas", stem, *self.round), "preguntas", content)

    def _titles_of(self, kind: str, **match: str) -> list[str]:
        prefix = self.base.as_posix() + "/"
        return [
            f"- [[{e.title}]]"
            for path, e in self.ledger.notes.items()
            if path.startswith(prefix)
            and e.kind == kind
            and all(getattr(e, k) == v for k, v in match.items())
        ]

    def _source(self) -> None:
        body = []
        transcript = self.document.is_transcript
        if poor := self.document.poor_pages:
            parts = ", ".join(self.document.where(n) for n in poor)
            body += [f"Partes casi sin texto: {parts}.", ""]
        if transcript:
            body += [
                "Transcripción automática de Google Meet: puede tener errores.",
                "Lo que se mostró en pantalla no está incluido.",
                "",
            ]
        else:
            body += ["Las figuras no se han leído.", ""]
        if transcript and self.draft.timeline:
            body += ["## Resumen por minuto", ""]
            moments: dict[int, list[str]] = {}
            for moment in self.draft.timeline:
                moments.setdefault(moment.page, []).append(line(moment.text))
            body += [
                f"- **{self.document.where(page)}**: {' '.join(texts)}"
                for page, texts in sorted(moments.items())
                if 1 <= page <= len(self.document.pages)
            ]
            body.append("")
        for kind, heading in (("concepto", "Conceptos"), ("ejercicio", "Ejercicios")):
            body += [f"## {heading}", "", *self._titles_of(kind, source=self.document.sha256), ""]
        properties = self._properties(
            "fuente",
            archivo=self.document.name,
            sha256=self.document.sha256,
            **(
                {"tramos": list(self.document.labels)}
                if transcript
                else {"paginas": len(self.document.pages)}
            ),
        )
        content = render_note(properties, self.document.name, body)
        self._write("Fuentes", self.source_title, "fuente", content)

    def _map(self) -> None:
        body = []
        for kind, heading in (
            ("concepto", "Conceptos, en orden de estudio"),
            ("ejercicio", "Ejercicios"),
            ("preguntas", "Preguntas"),
            ("fuente", "Fuentes"),
        ):
            body += [f"## {heading}", "", *self._titles_of(kind, map=self.map_name), ""]
        title = self._title("Mapa", self.map_name)
        content = render_note(self._properties("mapa"), f"Mapa: {self.map_name}", body)
        self._write("", title, "mapa", content)

    # ------------------------------------------------------------ writing

    def _write(
        self, folder: str, title: str, kind: str, content: str, names: list[str] | None = None
    ) -> None:
        write_managed_note(
            self.vault,
            self.ledger,
            self.course,
            folder,
            title,
            kind,
            content,
            self.report,
            source=self.document.sha256,
            map_name=self.map_name,
            names=names,
        )


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def _create(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)


def _replace(path: Path, content: str) -> None:
    tmp = path.with_name(f".{path.stem[:80]}.ponki-tmp")
    tmp.unlink(missing_ok=True)
    _create(tmp, content)
    tmp.replace(path)


def write_notes(
    store: NotesStore,
    course: NoteCourse,
    document: Document,
    draft: Draft,
    map_name: str,
    practice: int = 0,
    *,
    include_map: bool = True,
) -> BuildReport:
    writer = _Writer(store, course, document, draft, map_name, practice)
    try:
        return writer.run(include_map=include_map)
    finally:
        store.save_ledger(writer.ledger)  # also after a partial failure


def known_concepts(store: NotesStore, course: NoteCourse) -> list[str]:
    folder = store.vault / ROOT / course.folder / "Conceptos"
    return [p.stem.removeprefix(f"{course.prefix} - ") for p in sorted(folder.glob("*.md"))][:200]
