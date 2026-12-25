"""Structural HTML & accessibility snapshot parser for Moodle quizzes.

Adapted from MoodleSolver's ``parse.py`` (MIT License) and extended with full
BeautifulSoup4 HTML structural parsing supporting Spanish and English Moodle,
all 8 question types, images in stems and options, MathJax/MathML/LaTeX, tables,
and deterministic SHA-256 keys immune to Moodle's option randomization.
"""

import hashlib
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from ponki_contracts.quizzes import (
    ContentBlock,
    QuestionOption,
    QuestionType,
    QuizQuestionRecord,
)
from ponki_worker.integrations.moodle.brakes import HIDDEN, hidden_in_question
from ponki_worker.multimodal.formulas import extract_formulas

ANSWER_TYPES = ("radio", "checkbox", "combobox", "textbox")

_CHOICE_PREFIX = re.compile(r"^[a-zA-Z0-9][\.\)]\s+")
_TIMER_HMS = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})")
_TIMER_MS = re.compile(
    r"(?:Time left|Time remaining|Tiempo restante|Осталось)[^\d]*(\d{1,3}):(\d{2})",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").replace("\u200b", "").split())


def stable_option_key(content: list[ContentBlock]) -> str:
    """Deterministic SHA-256 key of an option's semantic content (survives Moodle shuffling)."""
    parts: list[str] = []
    for block in content:
        if block.type == "text":
            cleaned = _CHOICE_PREFIX.sub("", _norm(block.value)).casefold()
            parts.append(f"t:{cleaned}")
        elif block.type == "image":
            parts.append(f"i:{block.sha256 or block.value}")
        elif block.type == "latex":
            parts.append(f"l:{_norm(block.value)}")
        elif block.type == "table":
            parts.append(f"tb:{_norm(block.value)}")
    blob = "|".join(parts) or "empty"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def stable_question_key(
    question_type: QuestionType,
    content: list[ContentBlock],
    options: list[QuestionOption],
) -> str:
    """Deterministic SHA-256 key of a question independent of Moodle slot/option order."""
    stem_parts = [
        f"{b.type}:{b.sha256 or _norm(b.value).casefold()}" for b in content if b.value.strip()
    ]
    opt_keys = sorted(opt.option_key for opt in options)
    blob = f"{question_type.value}||{'|'.join(stem_parts)}||{'|'.join(opt_keys)}"
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def _table_to_markdown(table: Tag) -> str:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [_norm(cell.get_text(" ")) for cell in tr.find_all(["th", "td"])]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    padded = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(padded[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def extract_content_blocks(node: Tag | None, *, base_url: str = "") -> list[ContentBlock]:
    """Convert an HTML element into ordered ContentBlocks preserving text, images, latex, tables."""
    if node is None:
        return []
    blocks: list[ContentBlock] = []
    seen_formulas: set[str] = set()

    # Work on a shallow copy so we can extract formulas cleanly.
    html_str = str(node)
    formulas = extract_formulas(html_str)

    def _walk(el: Any) -> None:
        if isinstance(el, str):
            text = _norm(el)
            if text:
                if blocks and blocks[-1].type == "text":
                    blocks[-1] = ContentBlock(type="text", value=f"{blocks[-1].value} {text}")
                else:
                    blocks.append(ContentBlock(type="text", value=text))
            return
        if not isinstance(el, Tag):
            return
        name = el.name.lower()
        if name in ("script", "style", "noscript"):
            if name == "script" and "math/tex" in str(el.get("type") or "").lower():
                expr = _norm(el.get_text())
                if expr and expr not in seen_formulas:
                    seen_formulas.add(expr)
                    blocks.append(ContentBlock(type="latex", value=expr))
            return
        if name == "img":
            src = str(el.get("src") or "").strip()
            if src:
                resolved = (
                    src
                    if src.startswith("data:")
                    else (urljoin(base_url, src) if base_url else src)
                )
                blocks.append(ContentBlock(type="image", value=resolved))
            alt = _norm(str(el.get("alt") or ""))
            if alt and alt.lower() not in ("image", "imagen"):
                blocks.append(ContentBlock(type="text", value=f"[alt: {alt}]"))
            return
        if name == "svg":
            blocks.append(ContentBlock(type="image", value=str(el), mime_type="image/svg+xml"))
            return
        if name == "table":
            md = _table_to_markdown(el)
            if md:
                blocks.append(ContentBlock(type="table", value=md))
            # Also extract any images inside table cells.
            for img in el.find_all("img"):
                src = str(img.get("src") or "").strip()
                if src:
                    resolved = (
                        src
                        if src.startswith("data:")
                        else (urljoin(base_url, src) if base_url else src)
                    )
                    blocks.append(ContentBlock(type="image", value=resolved))
            return
        if name in ("math", "mjx-container"):
            ann = el.find("annotation")
            expr = (
                _norm(ann.get_text()) if ann else _norm(str(el.get("data-tex") or el.get_text(" ")))
            )
            if expr and expr not in seen_formulas:
                seen_formulas.add(expr)
                blocks.append(ContentBlock(type="latex", value=expr))
            return
        for child in el.children:
            _walk(child)

    _walk(node)

    # Append any inline TeX formulas detected in text nodes that weren't emitted as dedicated tags.
    for expr in formulas:
        if expr not in seen_formulas:
            seen_formulas.add(expr)
            blocks.append(ContentBlock(type="latex", value=expr))

    return blocks


def _extract_drag_drop_fields(que_tag: Tag) -> list[dict[str, Any]]:
    """Extract Moodle ddwtos / ddimageortext drop zones (input.placeinput) and draggable choices."""
    place_inputs = [
        inp
        for inp in que_tag.select("input.placeinput, input[type=hidden][class*=place]")
        if inp.get("name")
    ]
    if not place_inputs:
        return []
    drag_nodes = que_tag.select(".draghome")
    if not drag_nodes:
        return []

    choices_by_group: dict[str, list[dict[str, str]]] = {}
    all_choices: list[dict[str, str]] = []
    seen_choices: set[tuple[str, str]] = set()
    for idx, node in enumerate(drag_nodes, start=1):
        cls = " ".join(node.get("class") or [])
        m_choice = re.search(r"\bchoice(\d+)\b", cls)
        value = m_choice.group(1) if m_choice else str(idx)
        m_group = re.search(r"\bgroup(\d+)\b", cls)
        group = m_group.group(1) if m_group else "1"
        label = _norm(node.get_text(" "))
        if not label:
            img = node.find("img")
            label = _norm(str(img.get("alt") or "")) if img else f"Opción {value}"
        key = (group, value)
        if key in seen_choices:
            continue
        seen_choices.add(key)
        entry = {"value": value, "label": label}
        choices_by_group.setdefault(group, []).append(entry)
        all_choices.append(entry)

    if not all_choices:
        return []

    fields: list[dict[str, Any]] = []
    for idx, inp in enumerate(place_inputs):
        inp_cls = " ".join(inp.get("class") or [])
        m_place = re.search(r"\bplace(\d+)\b", inp_cls)
        place_num = m_place.group(1) if m_place else str(idx + 1)
        m_group = re.search(r"\bgroup(\d+)\b", inp_cls)
        group = m_group.group(1) if m_group else ""
        if not group:
            drop_el = que_tag.select_one(f".drop.place{place_num}, .place{place_num}.drop")
            if drop_el is not None:
                mg = re.search(r"\bgroup(\d+)\b", " ".join(drop_el.get("class") or []))
                if mg:
                    group = mg.group(1)
        opts = choices_by_group.get(group) if group and group in choices_by_group else all_choices
        fields.append(
            {
                "index": idx,
                "name": str(inp.get("name") or f"place_{place_num}"),
                "place": place_num,
                "prompt": f"Zona {place_num}",
                "kind": "dragdrop",
                "options": opts,
            }
        )
    return fields


def _classify_question(
    que_tag: Tag,
    choice_inputs: list[Tag],
    text_inputs: list[Tag],
    selects: list[Tag],
    dragdrop_fields: list[dict[str, Any]] | None = None,
) -> QuestionType:
    classes = " ".join(que_tag.get("class") or []).lower()
    if any(k in classes for k in ("ddwtos", "ddimageortext", "ddmarker")):
        if dragdrop_fields:
            return QuestionType.MATCHING
        return QuestionType.UNSUPPORTED
    if "gapselect" in classes:
        if selects:
            return QuestionType.SELECT
        return QuestionType.UNSUPPORTED
    if "essay" in classes:
        if text_inputs or que_tag.select("[contenteditable=true], .editor_atto_content"):
            return QuestionType.TEXT
        return QuestionType.UNSUPPORTED
    if que_tag.select(".draghome, .drag, .dropzone, .droppreview"):
        if dragdrop_fields:
            return QuestionType.MATCHING
        return QuestionType.UNSUPPORTED
    if "truefalse" in classes:
        return QuestionType.TRUE_FALSE
    if "numerical" in classes:
        return QuestionType.NUMERIC
    if "match" in classes and selects:
        return QuestionType.MATCHING
    if "shortanswer" in classes and text_inputs:
        return QuestionType.TEXT

    if choice_inputs:
        types = {str(i.get("type") or "radio").lower() for i in choice_inputs}
        if "checkbox" in types:
            return QuestionType.MULTIPLE_CHOICE
        if len(choice_inputs) == 2:
            labels = [
                _norm(i.parent.get_text(" ") if i.parent else "").casefold() for i in choice_inputs
            ]
            if any(w in " ".join(labels) for w in ("true", "false", "verdadero", "falso")):
                return QuestionType.TRUE_FALSE
        return QuestionType.SINGLE_CHOICE

    if selects:
        if len(selects) > 1 or que_tag.select("table.answer, .match"):
            return QuestionType.MATCHING
        return QuestionType.SELECT

    if text_inputs:
        if any(str(i.get("type") or "").lower() == "number" for i in text_inputs):
            return QuestionType.NUMERIC
        return QuestionType.TEXT

    return QuestionType.UNSUPPORTED


def parse_remaining_ms(text: str) -> int | None:
    m = _TIMER_HMS.search(text)
    if m:
        return (int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) * 1000
    m2 = _TIMER_MS.search(text)
    if m2:
        return (int(m2.group(1)) * 60 + int(m2.group(2))) * 1000
    return None


def parse_quiz_html(
    html: str,
    *,
    base_url: str = "",
    attempt_id: str | None = None,
    page: int = 0,
) -> list[QuizQuestionRecord]:
    """Parse one Moodle quiz page HTML (single or multi-question) into QuizQuestionRecords."""
    soup = BeautifulSoup(html, "html.parser")
    timer_el = soup.select_one("#quiz-time-left, #quiz-timer, .quiztimer")
    remaining_ms = parse_remaining_ms(timer_el.get_text(" ") if timer_el else soup.get_text(" "))

    questions: list[QuizQuestionRecord] = []
    que_nodes = soup.select(".que")
    for idx, que in enumerate(que_nodes):
        raw_qid = str(que.get("id") or que.get("data-question-id") or f"p{page}-q{idx + 1}")
        question_id = f"{attempt_id}:{raw_qid}" if attempt_id else raw_qid

        qtext_el = que.select_one(".qtext")
        stem_blocks = extract_content_blocks(qtext_el, base_url=base_url)
        pdf_urls: list[str] = []
        seen_pdfs: set[str] = set()
        pdf_scope = que.select_one(".formulation") or qtext_el or que
        for tag, attr in (
            ("a", "href"),
            ("iframe", "src"),
            ("embed", "src"),
            ("object", "data"),
        ):
            for el in pdf_scope.find_all(tag):
                raw_ref = str(el.get(attr) or "").strip()
                if not raw_ref or raw_ref.startswith(("#", "javascript:", "data:")):
                    continue
                resolved = urljoin(base_url.rstrip("/") + "/", raw_ref) if base_url else raw_ref
                if urlparse(resolved).path.lower().endswith(".pdf") and resolved not in seen_pdfs:
                    seen_pdfs.add(resolved)
                    pdf_urls.append(resolved)
                    if len(pdf_urls) >= 3:
                        break
            if len(pdf_urls) >= 3:
                break
        # Include ddimageortext background images rendered outside .qtext (in .ddarea/.droparea).
        seen_stem_imgs = {b.value for b in stem_blocks if b.type == "image"}
        for bg_img in que.select(".ddarea img.dropbackground, .droparea img"):
            src = str(bg_img.get("src") or "").strip()
            if not src:
                continue
            resolved = (
                src
                if src.startswith("data:")
                else (urljoin(base_url.rstrip("/") + "/", src) if base_url else src)
            )
            if resolved not in seen_stem_imgs:
                seen_stem_imgs.add(resolved)
                stem_blocks.append(ContentBlock(type="image", value=resolved))

        answer_el = que.select_one(".answer") or que.select_one(".ablock") or que
        choice_inputs = [
            inp
            for inp in answer_el.select("input[type=radio], input[type=checkbox]")
            if "clear" not in str(inp.get("name") or "").lower()
            and inp.find_parent(class_="qtype_multichoice_clearchoice") is None
        ]
        text_inputs = [
            inp
            for inp in answer_el.select("input[type=text], input[type=number], textarea")
            if "sesskey" not in str(inp.get("name") or "").lower()
        ]
        selects = [
            sel
            for sel in answer_el.select("select")
            if sel.find_parent(class_="othernav") is None and sel.find_parent("nav") is None
        ]
        dragdrop_fields = _extract_drag_drop_fields(que)

        qtype = _classify_question(que, choice_inputs, text_inputs, selects, dragdrop_fields)

        options: list[QuestionOption] = []
        written: list[Tag | None] = [qtext_el]  # what the teacher wrote, without Moodle's own UI
        option_meta: list[dict[str, Any]] = []
        for oi, inp in enumerate(choice_inputs):
            inp_id = str(inp.get("id") or "")
            label_el = answer_el.find("label", attrs={"for": inp_id}) if inp_id else None
            container = label_el or inp.find_parent(["div", "label", "li", "tr"]) or inp.parent
            opt_blocks = extract_content_blocks(
                container if isinstance(container, Tag) else None, base_url=base_url
            )
            written.append(container if isinstance(container, Tag) else None)
            if not opt_blocks:
                val = _norm(str(inp.get("value") or f"option-{oi}"))
                opt_blocks = [ContentBlock(type="text", value=val)]
            opt_key = stable_option_key(opt_blocks)
            options.append(QuestionOption(id=oi, option_key=opt_key, content=opt_blocks))
            option_meta.append(
                {
                    "id": oi,
                    "option_key": opt_key,
                    "input_id": inp_id,
                    "input_name": str(inp.get("name") or ""),
                    "input_value": str(inp.get("value") or ""),
                    "checked": inp.has_attr("checked"),
                }
            )

        select_meta: list[dict[str, Any]] = []
        for si, sel in enumerate(selects):
            row = sel.find_parent(["tr", "li", "div", "p"])
            prompt_cell = row.select_one("td.text, .text, label") if isinstance(row, Tag) else None
            prompt_text = _norm(prompt_cell.get_text(" ")) if prompt_cell else f"field_{si}"
            choices = [
                {
                    "value": str(o.get("value") or ""),
                    "label": _norm(o.get_text(" ")),
                }
                for o in sel.find_all("option")
                if _norm(o.get_text(" "))
            ]
            select_meta.append(
                {
                    "index": si,
                    "name": str(sel.get("name") or f"select_{si}"),
                    "prompt": prompt_text,
                    "options": choices,
                }
            )

        if dragdrop_fields and not select_meta:
            select_meta = dragdrop_fields

        text_meta = [
            {
                "index": ti,
                "name": str(inp.get("name") or f"text_{ti}"),
                "value": str(inp.get("value") or ""),
            }
            for ti, inp in enumerate(text_inputs)
        ]

        qno_el = que.select_one(".info .no .qno, .info .no")
        qno_text = _norm(qno_el.get_text(" ")) if qno_el else str(idx + 1)
        m_num = re.search(r"(\d+)", qno_text)
        q_index = (int(m_num.group(1)) - 1) if m_num else idx

        has_images = any(b.type == "image" for b in stem_blocks) or any(
            b.type == "image" for opt in options for b in opt.content
        )
        qkey = stable_question_key(qtype, stem_blocks, options)

        questions.append(
            QuizQuestionRecord(
                question_id=question_id,
                question_key=qkey,
                question_index=max(0, q_index),
                question_type=qtype,
                content=stem_blocks,
                options=options,
                has_images=has_images,
                remaining_ms=remaining_ms,
                metadata={
                    "raw_qid": raw_qid,
                    "page": page,
                    "option_inputs": option_meta,
                    "selects": select_meta,
                    "text_inputs": text_meta,
                    "is_essay": "essay" in " ".join(que.get("class") or []).lower(),
                    "is_drag_drop": bool(dragdrop_fields),
                    "pdf_urls": pdf_urls,
                    "classes": " ".join(que.get("class") or []),
                    HIDDEN: bool(hidden_in_question(written)),
                },
            )
        )
    return questions


def parse_extracted_dom(
    extracted: dict[str, Any], *, base_url: str = ""
) -> list[QuizQuestionRecord]:
    """Convert output from ``scripts/extract_question.js`` into QuizQuestionRecords."""
    attempt_id = extracted.get("attempt_id")
    page = int(extracted.get("page") or 0)
    remaining_ms = extracted.get("remaining_ms")
    out: list[QuizQuestionRecord] = []
    for idx, q in enumerate(extracted.get("questions") or []):
        html = q.get("html") or ""
        if html:
            parsed = parse_quiz_html(html, base_url=base_url, attempt_id=attempt_id, page=page)
            if parsed:
                rec = parsed[0]
                # Prefer data_uri captured from live browser canvas/img when available.
                stem_imgs = q.get("stem_images") or []
                new_content: list[ContentBlock] = []
                img_cursor = 0
                for blk in rec.content:
                    if blk.type == "image" and img_cursor < len(stem_imgs):
                        live = stem_imgs[img_cursor]
                        img_cursor += 1
                        uri = live.get("data_uri") or live.get("src") or blk.value
                        new_content.append(
                            blk.model_copy(
                                update={
                                    "value": uri,
                                    "width": live.get("width") or blk.width,
                                    "height": live.get("height") or blk.height,
                                }
                            )
                        )
                    else:
                        new_content.append(blk)
                # Append live-only canvas/dynamic images not represented as <img> in raw HTML.
                for live in stem_imgs[img_cursor:]:
                    uri = live.get("data_uri") or live.get("src") or ""
                    if uri:
                        new_content.append(
                            ContentBlock(
                                type="image",
                                value=uri,
                                width=live.get("width"),
                                height=live.get("height"),
                            )
                        )

                # Also carry over live option data_uris captured from the browser DOM.
                raw_opts = q.get("options") or []
                new_options: list[QuestionOption] = []
                for oi, opt_rec in enumerate(rec.options):
                    opt_imgs = (
                        raw_opts[oi].get("images") or []
                        if oi < len(raw_opts) and isinstance(raw_opts[oi], dict)
                        else []
                    )
                    if not opt_imgs:
                        new_options.append(opt_rec)
                        continue
                    opt_blocks: list[ContentBlock] = []
                    o_cursor = 0
                    for blk in opt_rec.content:
                        if blk.type == "image" and o_cursor < len(opt_imgs):
                            live = opt_imgs[o_cursor]
                            o_cursor += 1
                            uri = live.get("data_uri") or live.get("src") or blk.value
                            opt_blocks.append(
                                blk.model_copy(
                                    update={
                                        "value": uri,
                                        "width": live.get("width") or blk.width,
                                        "height": live.get("height") or blk.height,
                                    }
                                )
                            )
                        else:
                            opt_blocks.append(blk)
                    for live in opt_imgs[o_cursor:]:
                        uri = live.get("data_uri") or live.get("src") or ""
                        if uri:
                            opt_blocks.append(
                                ContentBlock(
                                    type="image",
                                    value=uri,
                                    width=live.get("width"),
                                    height=live.get("height"),
                                )
                            )
                    new_options.append(opt_rec.model_copy(update={"content": opt_blocks}))

                has_images = any(b.type == "image" for b in new_content) or any(
                    b.type == "image" for o in new_options for b in o.content
                )
                out.append(
                    rec.model_copy(
                        update={
                            "content": new_content,
                            "options": new_options,
                            "has_images": has_images,
                            "remaining_ms": remaining_ms
                            if remaining_ms is not None
                            else rec.remaining_ms,
                        }
                    )
                )
                continue
        # Fallback if raw HTML was omitted (e.g. lightweight mock DOM)
        raw_qid = str(q.get("question_id") or f"p{page}-q{idx + 1}")
        question_id = f"{attempt_id}:{raw_qid}" if attempt_id else raw_qid
        stem: list[ContentBlock] = []
        if q.get("qtext"):
            stem.append(ContentBlock(type="text", value=str(q["qtext"])))
        for img in q.get("stem_images") or []:
            val = img.get("data_uri") or img.get("src") or ""
            if val:
                stem.append(ContentBlock(type="image", value=val))
        opts: list[QuestionOption] = []
        for oi, opt in enumerate(q.get("options") or []):
            ob: list[ContentBlock] = []
            if opt.get("label"):
                ob.append(ContentBlock(type="text", value=str(opt["label"])))
            for img in opt.get("images") or []:
                val = img.get("data_uri") or img.get("src") or ""
                if val:
                    ob.append(ContentBlock(type="image", value=val))
            opts.append(QuestionOption(id=oi, option_key=stable_option_key(ob), content=ob))
        has_images = any(b.type == "image" for b in stem) or any(
            b.type == "image" for o in opts for b in o.content
        )
        in_types = {o.get("input_type") for o in (q.get("options") or [])}
        if q.get("has_drag_drop"):
            qtype = QuestionType.UNSUPPORTED
        elif "checkbox" in in_types:
            qtype = QuestionType.MULTIPLE_CHOICE
        elif opts:
            qtype = QuestionType.SINGLE_CHOICE
        elif q.get("selects"):
            qtype = QuestionType.MATCHING if len(q["selects"]) > 1 else QuestionType.SELECT
        elif q.get("text_inputs"):
            qtype = QuestionType.TEXT
        else:
            qtype = QuestionType.UNSUPPORTED
        out.append(
            QuizQuestionRecord(
                question_id=question_id,
                question_key=stable_question_key(qtype, stem, opts),
                question_index=idx,
                question_type=qtype,
                content=stem,
                options=opts,
                has_images=has_images,
                remaining_ms=remaining_ms,
                metadata={"raw_qid": raw_qid, "page": page},
            )
        )
    return out


def parse_review_html(html: str, *, attempt_id: str | None = None) -> dict[str, Any]:
    """Parse Moodle ``review.php`` ONLY after an attempt is closed.

    Returns ``{"available": bool, "raw_score": float|None, "max_score": float|None,
    "questions": {raw_qid: {"correct": bool|None, "score": float|None, "max_score": float|None,
    "correct_answer": dict|None}}}``.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ")
    lower = text.casefold()

    # Moodle explicitly states when review/grades are not yet permitted.
    blocked_markers = (
        "review not permitted",
        "revisión no permitida",
        "no se permite revisar",
        "not yet graded",
        "sin calificar aún",
        "calificación pendiente",
    )
    if any(marker in lower for marker in blocked_markers) and not soup.select(
        ".que .grade, .que .rightanswer"
    ):
        return {"available": False, "raw_score": None, "max_score": None, "questions": {}}

    raw_score: float | None = None
    max_score: float | None = None
    grade_match = re.search(
        r"(?:Grade|Calificaci[oó]n|Marks|Puntos|итоговая оценка)"
        r"[^\d]{0,40}(\d+(?:[.,]\d+)?)\s*(?:/|de|out of)\s*(\d+(?:[.,]\d+)?)",
        text,
        re.IGNORECASE,
    )
    if grade_match:
        raw_score = float(grade_match.group(1).replace(",", "."))
        max_score = float(grade_match.group(2).replace(",", "."))

    q_grades: dict[str, dict[str, Any]] = {}
    for idx, que in enumerate(soup.select(".que")):
        raw_qid = str(que.get("id") or que.get("data-question-id") or f"q-{idx + 1}")
        qid = f"{attempt_id}:{raw_qid}" if attempt_id else raw_qid
        classes = set(que.get("class") or [])

        correct: bool | None = None
        if "correct" in classes:
            correct = True
        elif "incorrect" in classes or "partiallycorrect" in classes:
            correct = False

        score: float | None = None
        q_max: float | None = None
        grade_el = que.select_one(".info .grade")
        if grade_el:
            gm = re.search(
                r"(\d+(?:[.,]\d+)?)\s*(?:out of|de|sobre|/)\s*(\d+(?:[.,]\d+)?)",
                grade_el.get_text(" "),
                re.IGNORECASE,
            )
            if gm:
                score = float(gm.group(1).replace(",", "."))
                q_max = float(gm.group(2).replace(",", "."))
                if correct is None and q_max > 0:
                    correct = score >= q_max - 1e-9

        right_el = que.select_one(".rightanswer")
        correct_answer = {"raw_text": _norm(right_el.get_text(" "))} if right_el else None

        if correct is not None or score is not None or correct_answer is not None:
            q_grades[qid] = {
                "raw_qid": raw_qid,
                "correct": correct,
                "score": score,
                "max_score": q_max,
                "correct_answer": correct_answer,
            }

    available = bool(q_grades) or (raw_score is not None and max_score is not None)
    return {
        "available": available,
        "raw_score": raw_score,
        "max_score": max_score,
        "questions": q_grades,
    }


def parse_page(snapshot: str) -> dict[str, Any]:
    """Compatibility accessibility-tree snapshot parser adapted from MoodleSolver ``parse.py``.

    Supports Spanish, English and Russian accessibility snapshots.
    """
    q: dict[str, Any] = {"type": "unknown"}
    m = re.search(r'heading "(?:Pregunta|Question|Вопрос)\s+(\d+)"', snapshot, re.IGNORECASE)
    q["number"] = int(m.group(1)) if m else None

    m = re.search(r"(?:Punt[oú]a|Mark[s]?|Балл):?\s*([\d,.]+)", snapshot, re.IGNORECASE)
    q["points"] = m.group(1) if m else None

    m = re.search(
        r'heading "(?:Texto de la pregunta|Question text|Текст вопроса)".*?\n.*?paragraph:\s*(.+)',
        snapshot,
        re.IGNORECASE,
    )
    q["text"] = m.group(1).strip() if m else None

    opts = []
    for match in re.finditer(r'(radio|checkbox) "([^"]+)" \[e(\d+)\]([^\n]*)', snapshot):
        opts.append(
            {
                "ref": "e" + match.group(3),
                "label": match.group(2),
                "type": match.group(1),
                "checked": "checked" in match.group(4),
            }
        )
    q["options"] = opts
    q["selects"] = [
        {"ref": "e" + r, "current": label}
        for label, r in re.findall(r'combobox[^"\n]*"([^"]+)" \[e(\d+)\]', snapshot)
    ]
    q["textboxes"] = [
        {"ref": "e" + r, "label": label}
        for label, r in re.findall(r'textbox "([^"]+)" \[e(\d+)\]', snapshot)
    ]
    m = re.search(
        r'button "(Página siguiente|Terminar intento[^"]*|Next page|Finish attempt[^"]*|'
        r'Следующая страница|Завершить попытку[^"]*)"[^\[]*\[e(\d+)\]',
        snapshot,
        re.IGNORECASE,
    )
    q["next_ref"] = "e" + m.group(2) if m else None
    q["next_label"] = m.group(1) if m else None
    remaining = parse_remaining_ms(snapshot)
    q["timer"] = remaining // 1000 if remaining is not None else None
    q["multi"] = any(o["type"] == "checkbox" for o in opts)
    q["has_image"] = bool(
        q["text"]
        and any(
            w in q["text"].lower() for w in ("imagen", "figura", "picture", "diagram", "картинк")
        )
    )
    return q
