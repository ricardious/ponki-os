"""Weekly study plan for Telegram and CLI (ADR-0023).

Combines upcoming UEDi deadlines, deduplicated class-announced dates, and local course knowledge
(study order and review gaps from ADR-0022) into a plain-text weekly plan with zero model calls.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from ponki_worker.academic.alerts import (
    DAYS,
    LOCAL,
    STALE_AFTER,
    unmatched_notices,
)
from ponki_worker.academic.sync import Snapshot, plain
from ponki_worker.notes.knowledge import (
    CourseKnowledge,
    UpcomingDate,
    course_upcoming,
    matches_course,
    scan_course,
)
from ponki_worker.notes.vault import NoteCourse, NotesStore
from ponki_worker.telegram import Fmt, clean_course_name

if TYPE_CHECKING:
    from ponki_worker.classes.notices import Notice

DEFAULT_PLAN_DAYS = 7
DEFAULT_HORIZON_DAYS = 14
MAX_DATES = 12
MAX_COURSES = 8
MAX_CONCEPTS_PER_COURSE = 4
MAX_ITEMS_PER_DAY = 3


@dataclass(frozen=True, slots=True)
class CoursePlan:
    course_name: str
    short_name: str
    upcoming: tuple[UpcomingDate, ...]
    knowledge: CourseKnowledge | None
    priority: tuple[int, float, int, str]

    @property
    def next_exam(self) -> UpcomingDate | None:
        return next((item for item in self.upcoming if item.is_exam), None)

    @property
    def next_deadline(self) -> UpcomingDate | None:
        return self.upcoming[0] if self.upcoming else None


@dataclass(frozen=True, slots=True)
class DayBlock:
    day: date
    items: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WeeklyPlan:
    start: date
    end: date
    days: int
    horizon_days: int
    milestones: tuple[tuple[str, UpcomingDate], ...]
    courses: tuple[CoursePlan, ...]
    schedule: tuple[DayBlock, ...]
    stale_hours: int | None = None

    @property
    def is_empty(self) -> bool:
        return not (self.milestones or self.courses)


def _clean(text: str, limit: int = 120) -> str:
    flat = " ".join(plain(text).split())
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def _strip_prefix(title: str, prefix: str) -> str:
    return title.removeprefix(f"{prefix} - ")


def _fmt_day(day: date) -> str:
    return f"{DAYS[day.weekday()].capitalize()} {day:%d/%m}"


def _fmt_when(item: UpcomingDate, fmt: Fmt) -> str:
    local = item.when.astimezone(LOCAL)
    hour = fmt.code(f"{local:%H:%M}") if item.timed else fmt.code("Sin hora")
    return f"{fmt.b(_fmt_day(local.date()))} {hour}"


def _days_until(when: datetime, today: date) -> int:
    return max(0, (when.astimezone(LOCAL).date() - today).days)


def _priority_key(
    course_name: str,
    upcoming: Sequence[UpcomingDate],
    knowledge: CourseKnowledge | None,
    now: datetime,
) -> tuple[int, float, int, str]:
    """Lower tuple = higher priority."""
    exam = next((u for u in upcoming if u.is_exam), None)
    if exam is not None:
        hours = max(0.0, (exam.when - now).total_seconds() / 3600)
        tier = 0 if hours <= 7 * 24 else 1
        return (tier, hours, 0, course_name.casefold())
    if upcoming:
        hours = max(0.0, (upcoming[0].when - now).total_seconds() / 3600)
        return (2, hours, 0, course_name.casefold())
    gaps = knowledge.gaps if knowledge is not None else None
    gap_weight = (
        (len(gaps.unverified_concepts) * 3 + len(gaps.draft_concepts) + len(gaps.proposals))
        if gaps is not None
        else 0
    )
    return (3, 0.0, -gap_weight, course_name.casefold())


def _study_targets(
    knowledge: CourseKnowledge | None, limit: int = MAX_CONCEPTS_PER_COURSE
) -> list[str]:
    """Ordered concept names most needing attention: unverified -> drafts -> unpracticed."""
    if knowledge is None or knowledge.is_empty:
        return []
    prefix = knowledge.course.prefix
    gaps = knowledge.gaps
    ordered: list[str] = []
    seen: set[str] = set()
    for group in (gaps.unverified_concepts, gaps.draft_concepts, gaps.unpracticed_concepts):
        for title in group:
            if title not in seen:
                seen.add(title)
                ordered.append(_strip_prefix(title, prefix))
                if len(ordered) == limit:
                    return ordered
    return ordered


def build_weekly_plan(
    snapshot: Snapshot | None,
    now: datetime | None = None,
    *,
    notices: Sequence["Notice"] = (),
    store: NotesStore | None = None,
    days: int = DEFAULT_PLAN_DAYS,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
) -> WeeklyPlan:
    """Build a prioritized weekly study plan from UEDi, class notices and local notes."""
    now = now or datetime.now(UTC)
    local_now = now.astimezone(LOCAL)
    today = local_now.date()
    end_date = today + timedelta(days=max(1, days) - 1)
    horizon_end = now + timedelta(days=max(days, horizon_days))

    clean_notices = unmatched_notices(snapshot, notices)
    matched_notice_ids: set[str] = set()
    course_plans: list[CoursePlan] = []
    milestones: list[tuple[str, UpcomingDate]] = []

    for raw_course in snapshot.courses if snapshot is not None else ():
        note_course = NoteCourse(raw_course.id, raw_course.name)
        for notice in clean_notices:
            if matches_course(notice.course, note_course):
                matched_notice_ids.add(notice.id)
        upcoming = [
            item
            for item in course_upcoming(note_course, snapshot, clean_notices, now)
            if now <= item.when <= horizon_end
        ]
        knowledge = (
            scan_course(store, note_course, snapshot=snapshot, notices=clean_notices, now=now)
            if store is not None
            else None
        )
        if knowledge is not None and knowledge.is_empty:
            knowledge = None
        has_gaps = knowledge is not None and knowledge.gaps.needs_attention
        if not upcoming and not has_gaps:
            continue
        short_name = note_course.folder
        for item in upcoming:
            milestones.append((short_name, item))
        course_plans.append(
            CoursePlan(
                course_name=raw_course.name,
                short_name=short_name,
                upcoming=tuple(upcoming),
                knowledge=knowledge,
                priority=_priority_key(short_name, upcoming, knowledge, now),
            )
        )

    # Keep class notices for courses not present in the UEDi snapshot (or when snapshot is None).
    orphan_by_course: dict[str, list[UpcomingDate]] = {}
    for notice in clean_notices:
        if notice.id in matched_notice_ids or not (now <= notice.when <= horizon_end):
            continue
        exam = notice.kind == "examen"
        item = UpcomingDate(
            when=notice.when,
            title=notice.what,
            kind="Examen" if exam else notice.kind.capitalize(),
            source="Clase",
            is_exam=exam,
            timed=notice.timed,
        )
        orphan_by_course.setdefault(notice.course, []).append(item)
    for course_label, items in orphan_by_course.items():
        items.sort(key=lambda u: (u.when, not u.is_exam, u.title.casefold()))
        for item in items:
            milestones.append((course_label, item))
        course_plans.append(
            CoursePlan(
                course_name=course_label,
                short_name=course_label,
                upcoming=tuple(items),
                knowledge=None,
                priority=_priority_key(course_label, items, None, now),
            )
        )

    milestones.sort(key=lambda pair: (pair[1].when, not pair[1].is_exam, pair[0].casefold()))
    course_plans.sort(key=lambda cp: cp.priority)

    # Distribute concrete blocks over the next `days` calendar days.
    day_list = [today + timedelta(days=offset) for offset in range(max(1, days))]
    buckets: dict[date, list[str]] = {d: [] for d in day_list}

    def add_to(day: date, text: str) -> bool:
        if day in buckets and len(buckets[day]) < MAX_ITEMS_PER_DAY and text not in buckets[day]:
            buckets[day].append(text)
            return True
        return False

    # 1. Fixed dates falling within the week.
    for course_label, item in milestones:
        item_day = item.when.astimezone(LOCAL).date()
        if item_day in buckets:
            icon = "🎯" if item.is_exam else "📌"
            label = clean_course_name(course_label)
            add_to(item_day, f"{icon} {_clean(item.title, 70)} ({_clean(label, 40)})")

    # 2. Study prep sessions before each prioritized course's exam / deadline.
    for cp in course_plans[:MAX_COURSES]:
        targets = _study_targets(cp.knowledge, limit=3)
        topic_hint = ", ".join(targets) if targets else None
        course_label = clean_course_name(cp.short_name)
        anchor = cp.next_exam or cp.next_deadline
        if anchor is not None:
            anchor_day = anchor.when.astimezone(LOCAL).date()
            if cp.next_exam is not None:
                # Two prep blocks for exams: 2 days before and 1 day before (clamped into window).
                preferred = [
                    min(end_date, max(today, anchor_day - timedelta(days=offset)))
                    for offset in (2, 1)
                ]
                label = (
                    f"📖 Repasar {_clean(course_label, 35)}: {topic_hint}"
                    if topic_hint
                    else f"📖 Preparar {_clean(anchor.title, 50)} ({_clean(course_label, 35)})"
                )
            else:
                preferred = [min(end_date, max(today, anchor_day - timedelta(days=1)))]
                label = f"✏️ Avanzar {_clean(anchor.title, 50)} ({_clean(course_label, 35)})"
            for day in dict.fromkeys(preferred):
                if add_to(day, label):
                    continue
                # Fallback to least busy day on or before the anchor.
                candidates = [d for d in day_list if d <= min(end_date, anchor_day)]
                if candidates:
                    best = min(candidates, key=lambda d: (len(buckets[d]), d))
                    add_to(best, label)
        elif topic_hint:
            # Maintenance review on the lightest day of the week.
            best = min(day_list, key=lambda d: (len(buckets[d]), d))
            add_to(best, f"📖 Repaso {_clean(course_label, 35)}: {topic_hint}")

    schedule = tuple(DayBlock(day=d, items=tuple(buckets[d])) for d in day_list if buckets[d])
    stale_hours: int | None = None
    if snapshot is not None and now - snapshot.taken_at > STALE_AFTER:
        stale_hours = int((now - snapshot.taken_at).total_seconds() // 3600)

    return WeeklyPlan(
        start=today,
        end=end_date,
        days=max(1, days),
        horizon_days=max(days, horizon_days),
        milestones=tuple(milestones[:MAX_DATES]),
        courses=tuple(course_plans[:MAX_COURSES]),
        schedule=schedule,
        stale_hours=stale_hours,
    )


def format_weekly_plan(
    snapshot: Snapshot | None,
    now: datetime | None = None,
    *,
    notices: Sequence["Notice"] = (),
    store: NotesStore | None = None,
    days: int = DEFAULT_PLAN_DAYS,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    html: bool = False,
) -> str:
    """Weekly study plan ready for Telegram HTML (html=True) or clean terminal text."""
    now = now or datetime.now(UTC)
    fmt = Fmt(html=html)
    plan = build_weekly_plan(
        snapshot, now, notices=notices, store=store, days=days, horizon_days=horizon_days
    )
    span = f"{_fmt_day(plan.start)} \u2013 {_fmt_day(plan.end)}"
    header = f"📅 {fmt.b('Plan de estudio')}\n{fmt.i(span)}"
    sections = [header]
    if plan.is_empty:
        sections.append(
            f"✅ Semana libre: sin entregas ni exámenes en los próximos {plan.horizon_days} días "
            "y sin repasos pendientes."
        )
        if plan.stale_hours is not None:
            sections.append(fmt.i(f"⚠️ Datos de hace {plan.stale_hours} h: la PC no sincronizó."))
        return "\n\n".join(sections)

    if plan.milestones:
        lines = [f"{fmt.b('Fechas clave')} {fmt.i(f'(próximos {plan.horizon_days} días)')}"]
        for course_label, item in plan.milestones:
            icon = "🎯" if item.is_exam else "📌"
            origin = " · clase" if item.source == "Clase" else ""
            course = _clean(clean_course_name(course_label), 40)
            lines.append(
                f"• {icon} {_fmt_when(item, fmt)} · {fmt.esc(_clean(item.title, 70))}\n"
                f"  {fmt.i(f'{course}{origin}')}"
            )
        sections.append("\n".join(lines))

    if plan.courses:
        course_blocks = [fmt.b("Prioridad por curso")]
        for index, cp in enumerate(plan.courses, 1):
            anchor = cp.next_exam or cp.next_deadline
            if anchor is not None:
                left = _days_until(anchor.when, plan.start)
                when_txt = "hoy" if left == 0 else f"en {left} d"
                reason = (
                    f"{fmt.esc(anchor.kind)}: {fmt.esc(_clean(anchor.title, 50))} "
                    f"{fmt.i(f'({when_txt})')}"
                )
            else:
                reason = fmt.i("repaso pendiente")
            name = _clean(clean_course_name(cp.short_name), 50)
            entry = [f"{index}. {fmt.b(name)} — {reason}"]
            if cp.knowledge is None:
                if cp.next_exam is not None:
                    entry.append(
                        f"   {fmt.i('Sin notas en la bóveda todavía')} "
                        f"({fmt.code('ponki notes build / class')})"
                    )
            else:
                gaps = cp.knowledge.gaps
                prefix = cp.knowledge.course.prefix
                if gaps.unverified_concepts:
                    names = ", ".join(
                        _strip_prefix(t, prefix) for t in gaps.unverified_concepts[:3]
                    )
                    extra = (
                        f" (+{len(gaps.unverified_concepts) - 3})"
                        if len(gaps.unverified_concepts) > 3
                        else ""
                    )
                    entry.append(f"   ⚠️ Verificar citas: {fmt.esc(names + extra)}")
                study = _study_targets(cp.knowledge, limit=MAX_CONCEPTS_PER_COURSE)
                if study:
                    entry.append(f"   📖 Repasar en orden: {fmt.esc(', '.join(study))}")
                elif cp.knowledge.concepts:
                    entry.append(
                        f"   ✅ Notas al día ({len(gaps.reviewed_concepts)}/"
                        f"{len(cp.knowledge.concepts)} revisados)"
                    )
                if gaps.proposals:
                    entry.append(f"   📝 Propuestas por revisar: {len(gaps.proposals)}")
            course_blocks.append("\n".join(entry))
        sections.append("\n\n".join(course_blocks))

    if plan.schedule:
        sched_lines = [fmt.b("Sugerencia día por día")]
        for block in plan.schedule:
            day_lines = [fmt.b(_fmt_day(block.day))]
            for item in block.items:
                day_lines.append(f"• {fmt.esc(item)}")
            sched_lines.append("\n".join(day_lines))
        sections.append("\n\n".join(sched_lines))

    if plan.stale_hours is not None:
        sections.append(fmt.i(f"⚠️ Datos de hace {plan.stale_hours} h: la PC no sincronizó."))

    return "\n\n".join(sections)
