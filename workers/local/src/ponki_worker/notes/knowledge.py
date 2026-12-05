"""Course knowledge base: study order, source index and review gaps (ADR-0022).

Everything here is local and deterministic: it reads the course's Markdown notes from the vault,
the local ledger, and synchronized dates (UEDi + class notices), without calling any model.
Vault notes are treated as untrusted text and owner edits are never overwritten.
"""

import json
import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from ponki_worker.academic.alerts import kind_name, unmatched_notices
from ponki_worker.academic.sync import Snapshot
from ponki_worker.notes.vault import (
    ROOT,
    BuildReport,
    Ledger,
    NoteCourse,
    NotesStore,
    key,
    line,
    render_note,
    safe_name,
    write_managed_note,
)

if TYPE_CHECKING:
    from ponki_worker.classes.notices import Notice

COURSE_MAP = "Curso"
LOCAL = ZoneInfo("America/Guatemala")
MAX_NOTE_BYTES = 256 * 1024
UPCOMING_AHEAD = timedelta(days=120)
_NOTICE_KIND_LABELS = {
    "examen": "Examen",
    "tarea": "Tarea",
    "entrega": "Entrega",
    "proyecto": "Proyecto",
    "otro": "Aviso",
}
_DATE_IN_TITLE = re.compile(r"\d{4}[\uff0f/-]\d{2}[\uff0f/-]\d{2}")

_WIKILINK = re.compile(r"\[\[([^\[\]|#\r\n]+?)(?:[|#][^\[\]\r\n]*)?\]\]")
_FRONTMATTER_KEY = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")
_RELATION = re.compile(r"^\s*-\s*(Requiere|Es parte de|Provoca|Contrasta con)\s+(.+?)\s*:\s*(.*)$")
_QUESTION_CALLOUT = re.compile(r"^\s*>\s*\[!question\]", re.IGNORECASE)
_PROPOSAL_SUFFIX = re.compile(r"\s+\(propuesta [0-9a-f]{8}\)$")
_SECTION_SUFFIX = re.compile(r"(?:\s*-\s*|\s+)Secci[oó]n\s+\S+\s*$", re.IGNORECASE)
_EXAM_WORDS = re.compile(
    r"\b(examen|ex[aá]menes|parcial\w*|corto\w*|final|quiz|evaluaci[oó]n)\b",
    re.IGNORECASE,
)

_RELATION_KIND = {
    "Requiere": "requires",
    "Es parte de": "part_of",
    "Provoca": "causes",
    "Contrasta con": "contrasts_with",
}


@dataclass(frozen=True, slots=True)
class UpcomingDate:
    when: datetime
    title: str
    kind: str
    source: str  # "UEDi" or "Clase"
    is_exam: bool
    timed: bool = True


@dataclass(frozen=True, slots=True)
class ConceptInfo:
    title: str
    name: str
    estado: str
    verificacion: str
    aliases: tuple[str, ...]
    sources: tuple[str, ...]
    requires: tuple[str, ...]
    part_of: tuple[str, ...]
    causes: tuple[str, ...]
    contrasts_with: tuple[str, ...]
    missing_prereqs: tuple[str, ...]
    owner_note: bool = False


@dataclass(frozen=True, slots=True)
class SourceInfo:
    title: str
    archivo: str
    kind: str  # "pdf" or "clase"
    detail: str  # e.g. "12 p." or "6 tramos"
    estado: str
    concepts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExerciseInfo:
    title: str
    estado: str
    concepts: tuple[str, ...]
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class QuestionSheetInfo:
    title: str
    estado: str
    question_count: int
    concepts: tuple[str, ...]
    sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProposalInfo:
    title: str
    target: str


@dataclass(frozen=True, slots=True)
class ReviewGaps:
    unverified_concepts: tuple[str, ...] = ()
    draft_concepts: tuple[str, ...] = ()
    reviewed_concepts: tuple[str, ...] = ()
    unpracticed_concepts: tuple[str, ...] = ()
    missing_prerequisites: tuple[tuple[str, tuple[str, ...]], ...] = ()
    draft_exercises: tuple[str, ...] = ()
    draft_questions: tuple[str, ...] = ()
    proposals: tuple[ProposalInfo, ...] = ()
    total_questions: int = 0

    @property
    def needs_attention(self) -> bool:
        return bool(
            self.unverified_concepts
            or self.draft_concepts
            or self.unpracticed_concepts
            or self.missing_prerequisites
            or self.draft_exercises
            or self.draft_questions
            or self.proposals
        )


@dataclass(frozen=True, slots=True)
class CourseKnowledge:
    course: NoteCourse
    map_name: str
    concepts: tuple[ConceptInfo, ...] = ()  # already in topological study order
    exercises: tuple[ExerciseInfo, ...] = ()
    questions: tuple[QuestionSheetInfo, ...] = ()
    sources: tuple[SourceInfo, ...] = ()
    proposals: tuple[ProposalInfo, ...] = ()
    upcoming: tuple[UpcomingDate, ...] = ()
    gaps: ReviewGaps = field(default_factory=ReviewGaps)
    available_maps: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.concepts or self.exercises or self.questions or self.sources)


# ---------------------------------------------------------------- frontmatter & safe reading


def _safe_read(vault: Path, path: Path) -> str | None:
    """Read a vault Markdown file up to MAX_NOTE_BYTES, ignoring symlinks outside the vault."""
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(vault.resolve()) or not resolved.is_file():
            return None
        with resolved.open("rb") as fh:
            raw = fh.read(MAX_NOTE_BYTES)
    except OSError:
        return None
    return raw.decode("utf-8", errors="replace")


def _parse_scalar(raw: str) -> str | list[str]:
    text = raw.strip()
    if not text:
        return ""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [part.strip().strip("\"'") for part in inner.split(",") if part.strip()]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def parse_frontmatter(text: str) -> tuple[dict[str, str | list[str]], str]:
    """Parse simple YAML/JSON frontmatter without executing arbitrary YAML."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, text
    props: dict[str, str | list[str]] = {}
    current_list: str | None = None
    for raw_line in lines[1:end]:
        if current_list is not None and re.match(r"^\s*-\s+", raw_line):
            item = re.sub(r"^\s*-\s+", "", raw_line).strip()
            parsed = _parse_scalar(item)
            target = props.get(current_list)
            if isinstance(target, list):
                target.append(parsed if isinstance(parsed, str) else ", ".join(parsed))
            continue
        match = _FRONTMATTER_KEY.match(raw_line)
        if not match:
            current_list = None
            continue
        name, value = match.group(1), match.group(2).strip()
        if not value:
            props[name] = []
            current_list = name
        else:
            props[name] = _parse_scalar(value)
            current_list = None
    body = "\n".join(lines[end + 1 :])
    return props, body


def _prop_str(props: dict[str, str | list[str]], name: str) -> str:
    value = props.get(name)
    if isinstance(value, str):
        return value.strip()
    return ""


def _prop_list(props: dict[str, str | list[str]], name: str) -> list[str]:
    value = props.get(name)
    if isinstance(value, list):
        return [item.strip() for item in value if item.strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _wikilinks(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for match in _WIKILINK.finditer(text):
        target = match.group(1).strip()
        if target:
            seen.setdefault(target, None)
    return list(seen)


def _heading(body: str, fallback: str) -> str:
    for raw_line in body.splitlines():
        if raw_line.startswith("# "):
            found = raw_line[2:].strip()
            if found:
                return found
    return fallback


# ---------------------------------------------------------------- course dates matching


def _strip_course_decorations(label: str) -> str:
    parts = [p.strip() for p in label.split(" - ") if not _DATE_IN_TITLE.search(p)]
    cleaned = " - ".join(p for p in parts if p) or label
    cleaned = re.sub(r"^clase\s+magistral\s+", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = _SECTION_SUFFIX.sub("", cleaned)
    return safe_name(cleaned)


def matches_course(label: str, course: NoteCourse) -> bool:
    """Whether a Moodle course label or class notice course name refers to ``course``."""
    label_key = key(_strip_course_decorations(label))
    if not label_key:
        return False
    return label_key in {key(course.folder), key(course.prefix)}


def _is_exam(kind: str, name: str) -> bool:
    return kind in ("examen", "quiz") or bool(_EXAM_WORDS.search(name))


def course_upcoming(
    course: NoteCourse,
    snapshot: Snapshot | None,
    notices: Sequence["Notice"],
    now: datetime | None = None,
) -> list[UpcomingDate]:
    """Upcoming exams, assignments and class notices for one course, sorted soonest first."""
    now = now or datetime.now(UTC)
    horizon = now + UPCOMING_AHEAD
    found: list[UpcomingDate] = []
    if snapshot is not None:
        matched = next((c for c in snapshot.courses if c.id == course.id), None)
        if matched is not None:
            for task in matched.assignments:
                if task.status == "submitted" or task.due is None:
                    continue
                if now <= task.due <= horizon:
                    exam = _is_exam("tarea", task.name)
                    found.append(
                        UpcomingDate(
                            when=task.due,
                            title=task.name,
                            kind="Examen" if exam else "Tarea",
                            source="UEDi",
                            is_exam=exam,
                        )
                    )
        for event in snapshot.events or []:
            if event.module == "assign" or not (now <= event.when <= horizon):
                continue
            if not matches_course(event.course, course):
                continue
            exam = _is_exam(event.module, event.name)
            label = kind_name(event.module).capitalize()
            found.append(
                UpcomingDate(
                    when=event.when,
                    title=event.name,
                    kind=label,
                    source="UEDi",
                    is_exam=exam,
                )
            )
    for notice in unmatched_notices(snapshot, notices):
        if not (now <= notice.when <= horizon):
            continue
        if not matches_course(notice.course, course):
            continue
        exam = _is_exam(notice.kind, notice.what)
        found.append(
            UpcomingDate(
                when=notice.when,
                title=notice.what,
                kind=_NOTICE_KIND_LABELS.get(notice.kind, notice.kind.capitalize()),
                source="Clase",
                is_exam=exam,
                timed=notice.timed,
            )
        )
    found.sort(key=lambda item: (item.when, not item.is_exam, item.title.casefold()))
    return found


# ---------------------------------------------------------------- topological study order


def _can_reach(graph: dict[str, set[str]], start: str, goal: str) -> bool:
    seen = {start}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        if current == goal:
            return True
        for nxt in graph.get(current, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def order_concepts(
    concepts: Sequence[ConceptInfo],
    source_order: dict[str, int] | None = None,
) -> list[ConceptInfo]:
    """Topological study order: prerequisites first, breaking cycles deterministically."""
    if not concepts:
        return []
    by_title = {c.title: c for c in concepts}
    order_hint = source_order or {}
    outgoing: dict[str, set[str]] = {c.title: set() for c in concepts}
    in_degree: dict[str, int] = {c.title: 0 for c in concepts}

    def add_edge(before: str, after: str) -> None:
        if before == after or before not in by_title or after not in by_title:
            return
        if after not in outgoing[before]:
            outgoing[before].add(after)
            in_degree[after] += 1

    # 1. Strict prerequisites: B requires A -> study A before B.
    for concept in concepts:
        for prereq in concept.requires:
            add_edge(prereq, concept.title)

    # 2. Hierarchy: B is part_of A -> introduce A before B, unless it conflicts with requires.
    for concept in concepts:
        for parent in concept.part_of:
            if (
                parent in by_title
                and parent != concept.title
                and not _can_reach(outgoing, concept.title, parent)
            ):
                add_edge(parent, concept.title)

    def priority(title: str) -> tuple[int, str]:
        return (order_hint.get(title, 10**9), title.casefold())

    remaining = set(by_title)
    result: list[ConceptInfo] = []
    while remaining:
        ready = [t for t in remaining if in_degree[t] == 0]
        if ready:
            chosen = min(ready, key=priority)
        else:
            # Cycle among remaining nodes: break deterministically by lowest in-degree.
            chosen = min(remaining, key=lambda t: (in_degree[t], *priority(t)))
        result.append(by_title[chosen])
        remaining.remove(chosen)
        for dependent in outgoing[chosen]:
            if dependent in remaining:
                in_degree[dependent] -= 1
    return result


# ---------------------------------------------------------------- vault scanning


def _ordered_unique(items: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def _section_lines(body: str, heading: str) -> list[str]:
    lines = body.splitlines()
    marker = f"## {heading}".casefold()
    collecting = False
    out: list[str] = []
    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("## "):
            if stripped.casefold() == marker:
                collecting = True
                continue
            if collecting:
                break
        elif collecting:
            out.append(raw_line)
    return out


def _scan_sources(
    vault: Path, course_dir: Path
) -> tuple[dict[str, SourceInfo], dict[str, list[str]]]:
    sources: dict[str, SourceInfo] = {}
    concept_to_sources: dict[str, list[str]] = {}
    folder = course_dir / "Fuentes"
    if not folder.is_dir():
        return sources, concept_to_sources
    for path in sorted(folder.glob("*.md")):
        text = _safe_read(vault, path)
        if text is None:
            continue
        props, body = parse_frontmatter(text)
        title = path.stem
        archivo = _prop_str(props, "archivo") or title
        tramos = _prop_list(props, "tramos")
        paginas = _prop_str(props, "paginas")
        if "tramos" in props:
            kind = "clase"
            detail = f"{len(tramos)} tramos" if tramos else "clase"
        else:
            kind = "pdf"
            detail = f"{paginas} p." if paginas else "PDF"
        estado = (_prop_str(props, "estado") or "borrador").casefold()
        listed_concepts = _ordered_unique(_wikilinks("\n".join(_section_lines(body, "Conceptos"))))
        for concept_title in listed_concepts:
            concept_to_sources.setdefault(concept_title, []).append(title)
        sources[title] = SourceInfo(
            title=title,
            archivo=archivo,
            kind=kind,
            detail=detail,
            estado=estado,
            concepts=listed_concepts,
        )
    return sources, concept_to_sources


def _scan_concepts(
    vault: Path,
    course: NoteCourse,
    course_dir: Path,
    ledger: Ledger,
    sources: dict[str, SourceInfo],
    concept_to_sources: dict[str, list[str]],
) -> dict[str, ConceptInfo]:
    folder = course_dir / "Conceptos"
    if not folder.is_dir():
        return {}
    base = Path(ROOT) / course.folder / "Conceptos"
    source_keys = {key(title): title for title in sources}

    # Pass 1: collect metadata and name/alias lookup table across all concepts in the course.
    raw_items: list[tuple[str, dict[str, str | list[str]], str, bool]] = []
    name_lookup: dict[str, str] = {}
    for path in sorted(folder.glob("*.md")):
        text = _safe_read(vault, path)
        if text is None:
            continue
        props, body = parse_frontmatter(text)
        title = path.stem
        rel_path = (base / path.name).as_posix()
        entry = ledger.notes.get(rel_path)
        owner_note = entry is None and _prop_str(props, "generado_por").casefold() != "ponki"
        raw_items.append((title, props, body, owner_note))
        stripped = title.removeprefix(f"{course.prefix} - ")
        heading = _heading(body, stripped)
        aliases = _prop_list(props, "aliases")
        extra_names = entry.names if entry is not None else []
        for candidate in (title, stripped, heading, *aliases, *extra_names):
            if k := key(candidate):
                name_lookup.setdefault(k, title)

    # Pass 2: resolve sources, relations and missing prerequisites.
    concepts: dict[str, ConceptInfo] = {}
    for title, props, body, owner_note in raw_items:
        stripped = title.removeprefix(f"{course.prefix} - ")
        name = _heading(body, stripped)
        estado_raw = _prop_str(props, "estado").casefold()
        estado = estado_raw or ("propia" if owner_note else "borrador")
        verificacion = _prop_str(props, "verificacion").casefold()
        if not verificacion and "cita no encontrada" in body.casefold():
            verificacion = "sin-verificar"
        aliases = tuple(_prop_list(props, "aliases"))

        linked_sources: list[str] = []
        for link in _wikilinks(body):
            resolved = source_keys.get(key(link))
            if resolved is not None:
                linked_sources.append(resolved)
            elif " - fuente - " in link.casefold():
                linked_sources.append(link)
        linked_sources.extend(concept_to_sources.get(title, ()))

        relations: dict[str, list[str]] = {
            "requires": [],
            "part_of": [],
            "causes": [],
            "contrasts_with": [],
        }
        missing_prereqs: list[str] = []
        rel_lines = _section_lines(body, "Relaciones") or body.splitlines()
        for raw_line in rel_lines:
            match = _RELATION.match(raw_line)
            if not match:
                continue
            kind = _RELATION_KIND[match.group(1)]
            target_raw = match.group(2).strip()
            links = _wikilinks(target_raw)
            if links:
                target_label = links[0]
                resolved = name_lookup.get(key(target_label))
                if resolved is not None:
                    relations[kind].append(resolved)
                elif kind == "requires":
                    missing_prereqs.append(target_label)
            else:
                resolved = name_lookup.get(key(target_raw))
                if resolved is not None:
                    relations[kind].append(resolved)
                elif kind == "requires" and target_raw:
                    missing_prereqs.append(target_raw)

        concepts[title] = ConceptInfo(
            title=title,
            name=name,
            estado=estado,
            verificacion=verificacion,
            aliases=aliases,
            sources=_ordered_unique(linked_sources),
            requires=_ordered_unique(relations["requires"]),
            part_of=_ordered_unique(relations["part_of"]),
            causes=_ordered_unique(relations["causes"]),
            contrasts_with=_ordered_unique(relations["contrasts_with"]),
            missing_prereqs=_ordered_unique(missing_prereqs),
            owner_note=owner_note,
        )
    return concepts


def _concept_lookup(concepts: dict[str, ConceptInfo], prefix: str) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for title, concept in concepts.items():
        for candidate in (
            title,
            concept.name,
            title.removeprefix(f"{prefix} - "),
            *concept.aliases,
        ):
            if k := key(candidate):
                lookup.setdefault(k, title)
    return lookup


def _scan_exercises(
    vault: Path,
    course_dir: Path,
    concept_lookup: dict[str, str],
    source_keys: dict[str, str],
) -> dict[str, ExerciseInfo]:
    folder = course_dir / "Ejercicios"
    if not folder.is_dir():
        return {}
    found: dict[str, ExerciseInfo] = {}
    for path in sorted(folder.glob("*.md")):
        text = _safe_read(vault, path)
        if text is None:
            continue
        props, body = parse_frontmatter(text)
        estado = (_prop_str(props, "estado") or "borrador").casefold()
        linked_concepts: list[str] = []
        linked_sources: list[str] = []
        for link in _wikilinks(body):
            k = key(link)
            if k in source_keys:
                linked_sources.append(source_keys[k])
            elif k in concept_lookup:
                linked_concepts.append(concept_lookup[k])
        found[path.stem] = ExerciseInfo(
            title=path.stem,
            estado=estado,
            concepts=_ordered_unique(linked_concepts),
            sources=_ordered_unique(linked_sources),
        )
    return found


def _scan_questions(
    vault: Path,
    course_dir: Path,
    concept_lookup: dict[str, str],
    source_keys: dict[str, str],
) -> dict[str, QuestionSheetInfo]:
    folder = course_dir / "Preguntas"
    if not folder.is_dir():
        return {}
    found: dict[str, QuestionSheetInfo] = {}
    for path in sorted(folder.glob("*.md")):
        text = _safe_read(vault, path)
        if text is None:
            continue
        props, body = parse_frontmatter(text)
        estado = (_prop_str(props, "estado") or "borrador").casefold()
        count = sum(1 for raw_line in body.splitlines() if _QUESTION_CALLOUT.match(raw_line))
        linked_concepts: list[str] = []
        linked_sources: list[str] = []
        for link in _wikilinks(body):
            k = key(link)
            if k in source_keys:
                linked_sources.append(source_keys[k])
            elif k in concept_lookup:
                linked_concepts.append(concept_lookup[k])
        found[path.stem] = QuestionSheetInfo(
            title=path.stem,
            estado=estado,
            question_count=count,
            concepts=_ordered_unique(linked_concepts),
            sources=_ordered_unique(linked_sources),
        )
    return found


def _scan_proposals(vault: Path, course_dir: Path) -> list[ProposalInfo]:
    folder = course_dir / "Propuestas"
    if not folder.is_dir():
        return []
    found: list[ProposalInfo] = []
    for path in sorted(folder.glob("*.md")):
        if _safe_read(vault, path) is None:
            continue
        title = path.stem
        target = _PROPOSAL_SUFFIX.sub("", title)
        found.append(ProposalInfo(title=title, target=target))
    return found


def _available_maps(course: NoteCourse, course_dir: Path, ledger: Ledger) -> tuple[str, ...]:
    prefix = (Path(ROOT) / course.folder).as_posix() + "/"
    maps: dict[str, str] = {}
    for path_str, entry in ledger.notes.items():
        if path_str.startswith(prefix) and entry.map:
            maps.setdefault(key(entry.map), entry.map)
    map_prefix = f"{course.prefix} - Mapa - "
    if course_dir.is_dir():
        for path in sorted(course_dir.glob("*.md")):
            if path.stem.startswith(map_prefix):
                name = path.stem.removeprefix(map_prefix).strip()
                if name:
                    maps.setdefault(key(name), name)
    return tuple(maps.values())


def scan_course(
    store: NotesStore,
    course: NoteCourse,
    map_name: str | None = None,
    *,
    snapshot: Snapshot | None = None,
    notices: Sequence["Notice"] = (),
    now: datetime | None = None,
) -> CourseKnowledge:
    """Scan the vault for one course, order concepts, and compute review gaps."""
    vault = store.vault
    ledger = store.ledger()
    course_dir = vault / ROOT / course.folder
    effective_map = safe_name(map_name) if map_name else COURSE_MAP
    whole_course = key(effective_map) == key(COURSE_MAP)

    sources, concept_to_sources = _scan_sources(vault, course_dir)
    concepts = _scan_concepts(vault, course, course_dir, ledger, sources, concept_to_sources)
    concept_lookup = _concept_lookup(concepts, course.prefix)
    source_keys = {key(title): title for title in sources}
    exercises = _scan_exercises(vault, course_dir, concept_lookup, source_keys)
    questions = _scan_questions(vault, course_dir, concept_lookup, source_keys)
    proposals = _scan_proposals(vault, course_dir)
    maps = _available_maps(course, course_dir, ledger)

    # Track ledger insertion order so independent concepts keep a stable, natural order.
    base_prefix = (Path(ROOT) / course.folder).as_posix() + "/"
    source_order: dict[str, int] = {}
    ledger_by_kind: dict[str, set[str]] = {
        "concepto": set(),
        "ejercicio": set(),
        "preguntas": set(),
        "fuente": set(),
    }
    for index, (path_str, entry) in enumerate(ledger.notes.items()):
        if not path_str.startswith(base_prefix):
            continue
        if entry.kind == "concepto":
            source_order.setdefault(entry.title, index)
        if (
            not whole_course
            and key(entry.map) == key(effective_map)
            and entry.kind in ledger_by_kind
        ):
            ledger_by_kind[entry.kind].add(entry.title)

    if whole_course:
        scoped_sources = list(sources.values())
        scoped_concepts = list(concepts.values())
        scoped_exercises = list(exercises.values())
        scoped_questions = list(questions.values())
        scoped_proposals = proposals
    else:
        source_titles = {t for t in ledger_by_kind["fuente"] if t in sources}
        concept_titles = {t for t in ledger_by_kind["concepto"] if t in concepts}
        # Include concepts linked by or citing a source of this partial (e.g. owner-edited).
        for title, concept in concepts.items():
            if any(src in source_titles for src in concept.sources):
                concept_titles.add(title)
        exercise_titles = {t for t in ledger_by_kind["ejercicio"] if t in exercises}
        for title, ex in exercises.items():
            if any(src in source_titles for src in ex.sources):
                exercise_titles.add(title)
        question_titles = {t for t in ledger_by_kind["preguntas"] if t in questions}
        for title, qsheet in questions.items():
            if any(src in source_titles for src in qsheet.sources):
                question_titles.add(title)
        map_title = safe_name(f"{course.prefix} - Mapa - {effective_map}")
        all_scoped = (
            concept_titles | exercise_titles | question_titles | source_titles | {map_title}
        )
        scoped_sources = [sources[t] for t in sorted(source_titles)]
        scoped_concepts = [concepts[t] for t in concept_titles]
        scoped_exercises = [exercises[t] for t in sorted(exercise_titles)]
        scoped_questions = [questions[t] for t in sorted(question_titles)]
        scoped_proposals = [p for p in proposals if p.target in all_scoped]

    ordered = order_concepts(scoped_concepts, source_order)

    # Compute review gaps.
    practiced: set[str] = set()
    for ex in scoped_exercises:
        practiced.update(ex.concepts)
    for qsheet in scoped_questions:
        practiced.update(qsheet.concepts)

    missing_map: dict[str, list[str]] = {}
    for concept in ordered:
        for req in concept.missing_prereqs:
            missing_map.setdefault(req, []).append(concept.title)
    missing_sorted = tuple(
        (name, tuple(dependents))
        for name, dependents in sorted(
            missing_map.items(), key=lambda pair: (-len(pair[1]), pair[0].casefold())
        )
    )

    gaps = ReviewGaps(
        unverified_concepts=tuple(c.title for c in ordered if c.verificacion == "sin-verificar"),
        draft_concepts=tuple(c.title for c in ordered if c.estado not in ("revisada", "propia")),
        reviewed_concepts=tuple(c.title for c in ordered if c.estado in ("revisada", "propia")),
        unpracticed_concepts=tuple(c.title for c in ordered if c.title not in practiced),
        missing_prerequisites=missing_sorted,
        draft_exercises=tuple(
            e.title for e in scoped_exercises if e.estado not in ("revisada", "propia")
        ),
        draft_questions=tuple(
            q.title for q in scoped_questions if q.estado not in ("revisada", "propia")
        ),
        proposals=tuple(scoped_proposals),
        total_questions=sum(q.question_count for q in scoped_questions),
    )

    upcoming = tuple(course_upcoming(course, snapshot, notices, now))
    return CourseKnowledge(
        course=course,
        map_name=effective_map,
        concepts=tuple(ordered),
        exercises=tuple(scoped_exercises),
        questions=tuple(scoped_questions),
        sources=tuple(scoped_sources),
        proposals=tuple(scoped_proposals),
        upcoming=upcoming,
        gaps=gaps,
        available_maps=maps,
    )


# ---------------------------------------------------------------- rendering & writing


def _wikilink(stem: str) -> str:
    clean = re.sub(r"[\r\n\[\]|#]", "", stem).strip()
    return f"[[{clean}]]" if clean else ""


def _format_upcoming_date(item: UpcomingDate) -> str:
    local = item.when.astimezone(LOCAL)
    when = f"{local:%Y-%m-%d %H:%M}" if item.timed else f"{local:%Y-%m-%d} (sin hora)"
    kind = f"**{line(item.kind)}**" if item.is_exam else line(item.kind)
    return f"- **{when}** — {kind}: {line(item.title)} ({item.source})"


def render_course_map(knowledge: CourseKnowledge) -> str:
    """Render the Obsidian study map note for a course or partial."""
    gaps = knowledge.gaps
    pdfs = sum(1 for s in knowledge.sources if s.kind == "pdf")
    classes = sum(1 for s in knowledge.sources if s.kind == "clase")
    source_parts = []
    if pdfs:
        source_parts.append(f"{pdfs} PDF" if pdfs == 1 else f"{pdfs} PDFs")
    if classes:
        source_parts.append(f"{classes} clase" if classes == 1 else f"{classes} clases")
    source_detail = f" ({', '.join(source_parts)})" if source_parts else ""

    summary = (
        f"Resumen: {len(gaps.reviewed_concepts)}/{len(knowledge.concepts)} conceptos revisados"
        f" · {len(gaps.unverified_concepts)} sin verificar"
        f" · {len(knowledge.exercises)} ejercicios"
        f" · {gaps.total_questions} preguntas"
        f" · {len(knowledge.sources)} fuentes{source_detail}."
    )
    body: list[str] = [summary, ""]

    if knowledge.upcoming:
        body += ["## Próximas fechas", ""]
        body += [_format_upcoming_date(item) for item in knowledge.upcoming]
        body.append("")

    body += ["## Qué falta repasar", ""]
    gap_lines: list[str] = []
    if gaps.unverified_concepts:
        links = ", ".join(_wikilink(t) for t in gaps.unverified_concepts)
        gap_lines.append(f"- ⚠️ Citas sin verificar ({len(gaps.unverified_concepts)}): {links}")
    if gaps.draft_concepts:
        links = ", ".join(_wikilink(t) for t in gaps.draft_concepts)
        gap_lines.append(f"- Borradores sin revisar ({len(gaps.draft_concepts)}): {links}")
    if gaps.unpracticed_concepts:
        links = ", ".join(_wikilink(t) for t in gaps.unpracticed_concepts)
        gap_lines.append(
            f"- Conceptos sin ejercicios ni preguntas ({len(gaps.unpracticed_concepts)}): {links}"
        )
    if gaps.missing_prerequisites:
        items = [
            f"«{line(name)}» (requerido por {', '.join(_wikilink(d) for d in deps)})"
            for name, deps in gaps.missing_prerequisites
        ]
        gap_lines.append(f"- Prerrequisitos sin nota ({len(items)}): {'; '.join(items)}")
    if gaps.proposals:
        links = ", ".join(_wikilink(p.title) for p in gaps.proposals)
        gap_lines.append(f"- Propuestas pendientes en Propuestas ({len(gaps.proposals)}): {links}")
    if gaps.draft_exercises:
        gap_lines.append(f"- Ejercicios en borrador: {len(gaps.draft_exercises)}")
    if gaps.draft_questions:
        gap_lines.append(f"- Hojas de preguntas en borrador: {len(gaps.draft_questions)}")
    if gap_lines:
        body += gap_lines
    else:
        body.append("Todo revisado y cubierto por ahora.")
    body.append("")

    body += ["## Conceptos, en orden de estudio", ""]
    scoped_titles = {c.title for c in knowledge.concepts}
    for number, concept in enumerate(knowledge.concepts, 1):
        meta = [concept.estado]
        if concept.verificacion == "sin-verificar":
            meta.append("⚠️ sin verificar")
        reqs = [r for r in concept.requires if r in scoped_titles]
        if reqs:
            meta.append("requiere: " + ", ".join(_wikilink(r) for r in reqs))
        parts = [p for p in concept.part_of if p in scoped_titles]
        if parts:
            meta.append("parte de: " + ", ".join(_wikilink(p) for p in parts))
        if concept.sources:
            meta.append("fuentes: " + ", ".join(_wikilink(s) for s in concept.sources))
        body.append(f"{number}. {_wikilink(concept.title)} — {' · '.join(meta)}")
    body.append("")

    body += ["## Ejercicios", ""]
    for ex in knowledge.exercises:
        meta = [ex.estado]
        if ex.concepts:
            meta.append("conceptos: " + ", ".join(_wikilink(c) for c in ex.concepts))
        body.append(f"- {_wikilink(ex.title)} — {' · '.join(meta)}")
    body.append("")

    body += ["## Preguntas", ""]
    for qsheet in knowledge.questions:
        meta = [qsheet.estado]
        if qsheet.question_count:
            word = "pregunta" if qsheet.question_count == 1 else "preguntas"
            meta.append(f"{qsheet.question_count} {word}")
        body.append(f"- {_wikilink(qsheet.title)} — {' · '.join(meta)}")
    body.append("")

    body += ["## Fuentes", ""]
    for src in knowledge.sources:
        kind = "Clase" if src.kind == "clase" else "PDF"
        detail = f" ({line(src.detail)})" if src.detail else ""
        body.append(f"- {_wikilink(src.title)} — {kind}{detail}")
    body.append("")

    properties: dict[str, object] = {
        "tipo": "mapa",
        "curso": knowledge.course.name,
        "estado": "borrador",
        "generado_por": "ponki",
        "parcial": knowledge.map_name,
    }
    return render_note(properties, f"Mapa: {knowledge.map_name}", body)


def write_course_map(
    store: NotesStore,
    course: NoteCourse,
    map_name: str | None = None,
    *,
    snapshot: Snapshot | None = None,
    notices: Sequence["Notice"] = (),
    now: datetime | None = None,
    report: BuildReport | None = None,
) -> tuple[CourseKnowledge, BuildReport]:
    """Scan the course, render its ordered map and write it safely to the vault."""
    knowledge = scan_course(store, course, map_name, snapshot=snapshot, notices=notices, now=now)
    out_report = report if report is not None else BuildReport()
    title = safe_name(f"{course.prefix} - Mapa - {knowledge.map_name}")
    content = render_course_map(knowledge)
    ledger = store.ledger()
    try:
        write_managed_note(
            store.vault,
            ledger,
            course,
            "",
            title,
            "mapa",
            content,
            out_report,
            source="knowledge-map",
            map_name=knowledge.map_name,
        )
    finally:
        store.save_ledger(ledger)
    return knowledge, out_report
