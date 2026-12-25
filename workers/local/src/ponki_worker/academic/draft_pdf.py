"""Deterministic layout for owner-requested assignment PDFs."""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import typst
from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from ponki_worker.academic.document import (
    NUMBERED,
    Document,
    Prose,
    Table,
    plain_document,
    typeset,
)
from ponki_worker.academic.pdf_profile import LABELS

PdfTemplate = Literal[
    "minimalista",
    "word",
    "academico",
    "laboratorio",
    "ejercicios",
    "universitaria",
    "latex",
    "informe",
    "tecnico",
]


@dataclass(frozen=True)
class PdfStyle:
    structure: str
    cover: bool = False


PDF_TEMPLATES: dict[PdfTemplate, PdfStyle] = {
    "minimalista": PdfStyle("Usa títulos breves y párrafos directos."),
    "word": PdfStyle("Usa títulos y párrafos convencionales."),
    "universitaria": PdfStyle("Usa secciones y conclusiones.", cover=True),
    "latex": PdfStyle("Usa resumen, secciones y conclusiones. Escribe fórmulas en Unicode."),
    "informe": PdfStyle(
        "Organiza el informe en objetivos, método, resultados y conclusiones.", cover=True
    ),
    "academico": PdfStyle(
        "Usa introducción, secciones y referencias si corresponden.",
    ),
    "laboratorio": PdfStyle(
        "Organiza en objetivos, procedimiento, resultados y conclusiones.",
    ),
    "ejercicios": PdfStyle(
        "Enumera los problemas y separa desarrollo y respuesta.",
    ),
    "tecnico": PdfStyle(
        "Estilo técnico monocromático sin portada por defecto. Organiza en objetivos, "
        "evidencia o desarrollo, tablas y conclusión.",
    ),
}

_GRAPHVIZ_MAX_BYTES = 20_000
_GRAPHVIZ_TIMEOUT_S = 8.0
_GRAPHVIZ_UNSAFE_RE = re.compile(
    r"(?:\b(?:image|shapefile|fontpath|imagepath|stylesheet|url|href)\s*=|<\s*img\b)",
    re.IGNORECASE,
)


def _render_graphviz_svg(dot_source: str) -> str | None:
    """Render untrusted Graphviz DOT source to SVG safely; return None on fallback."""
    source = dot_source.strip()
    if not source or len(source.encode("utf-8")) > _GRAPHVIZ_MAX_BYTES:
        return None
    if _GRAPHVIZ_UNSAFE_RE.search(source):
        return None
    dot = shutil.which("dot")
    if not dot:
        return None
    try:
        proc = subprocess.run(  # noqa: S603 - dot path resolved via shutil.which, static args, stdin only
            [
                dot,
                "-Tsvg",
                "-Gfontname=Liberation Sans",
                "-Nfontname=Liberation Sans",
                "-Efontname=Liberation Sans",
            ],
            input=source.encode("utf-8"),
            capture_output=True,
            timeout=_GRAPHVIZ_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    svg = proc.stdout.decode("utf-8", errors="ignore").strip()
    if "<svg" not in svg or "</svg>" not in svg:
        return None
    return svg


def _resolve_diagrams(blocks: list[dict]) -> list[dict]:
    """Convert structured DOT diagram blocks to SVG or fall back to plain code blocks."""
    resolved: list[dict] = []
    for block in blocks:
        if block.get("kind") == "diagram":
            raw = str(block.get("value") or "")
            svg = _render_graphviz_svg(raw)
            if svg:
                resolved.append({"kind": "diagram_svg", "value": svg})
            else:
                resolved.append({"kind": "code_block", "value": raw})
        else:
            resolved.append(block)
    return resolved


def pdf_escape(text: str) -> str:
    encoded = text.encode("latin-1", errors="replace").decode("latin-1")
    return encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def encode_pdf(pages: list[list[str]]) -> bytes:
    """Serialize pages with local PDF fonts and a standard cross-reference table."""
    objects: list[bytes] = []

    def add_obj(data: bytes) -> int:
        objects.append(data)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")  # placeholder 2
    font_id = add_obj(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    bold_id = add_obj(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
    )
    page_ids: list[int] = []
    for cmds in pages:
        stream = "\n".join(cmds).encode("latin-1", errors="replace")
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R /F2 {bold_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode(
        "ascii"
    )
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(obj)
        buf.extend(b"\nendobj\n")

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(buf)


def _normalize_tables(body: str, root: SyntaxTreeNode) -> str:
    """Preserve old pipe tables and inline code without changing fenced examples."""
    # Normalize only detected table/paragraph spans, leaving fenced examples untouched.
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for node in reversed(root.children):
        if node.type not in {"paragraph", "table"} or not node.map:
            continue
        start, end = node.map
        rows = lines[start:end]
        if len(rows) < 2 or not all("|" in row for row in rows):
            continue
        if node.type == "paragraph" and not all(
            row.strip().startswith("|") and row.strip().endswith("|") for row in rows
        ):
            continue
        # A pipe in inline code is data, not a cell separator.
        rows = [
            re.sub(r"`[^`]+?`", lambda m: re.sub(r"(?<!\\)\|", r"\\|", m[0]), row) for row in rows
        ]
        if node.type == "paragraph":
            widths = {len(re.findall(r"(?<!\\)\|", row)) - 1 for row in rows}
            if len(widths) != 1 or not 2 <= min(widths) <= 8:
                continue
            rows.insert(1, "|" + "---|" * min(widths))
        lines[start:end] = rows
    return "\n".join(lines)


def _blocks(body: str, template: PdfTemplate) -> list[dict]:
    """Parse Markdown into data only. Never compile user input as Typst or load external assets."""
    parser = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    root = SyntaxTreeNode(parser.parse(body))
    if len(root.children) == 1 and root.children[0].type == "fence":
        fence = root.children[0]
        if fence.info.strip().lower() in {"markdown", "md"}:
            body = fence.content
            root = SyntaxTreeNode(parser.parse(body))

    normalized = _normalize_tables(body, root)
    if normalized != body:
        root = SyntaxTreeNode(parser.parse(normalized))

    # Never mix our numbers with the ones the author already wrote.
    own_numbers = any(
        node.type == "heading" and node.children and NUMBERED.match(node.children[0].content)
        for node in root.children
    )
    section = 0

    def convert(node: SyntaxTreeNode) -> dict:
        nonlocal section
        kind = node.type
        if kind == "fence" and node.info.strip().lower() in {"dot", "graphviz"}:
            svg = _render_graphviz_svg(node.content)
            if svg:
                return {"kind": "diagram_svg", "value": svg}
            return {"kind": "fence", "value": node.content}
        if kind in {"text", "code_inline", "fence", "code_block"}:
            return {"kind": kind, "value": node.content}
        if kind == "table":
            rows = [
                [convert(cell) for cell in row.children]
                for group in node.children
                for row in group.children
            ]
            return {"kind": "table", "value": rows}
        result = {"kind": kind, "value": [convert(child) for child in node.children]}
        if kind == "heading":
            title = node.children[0].content.strip()
            numbered = not own_numbers and template in {
                "academico",
                "laboratorio",
                "universitaria",
                "latex",
            }
            if numbered and not (template == "latex" and title.casefold() == "resumen"):
                section += 1
                result["value"].insert(0, {"kind": "text", "value": f"{section}. "})
        elif kind == "ordered_list":
            result["start"] = int(node.attrs.get("start", 1))
        elif kind in {"link", "image"}:
            # Keep references readable, without active links or resource fetching.
            url = str(node.attrs.get("href" if kind == "link" else "src", ""))
            if (
                url
                and not url.startswith("data:")
                and not (len(node.children) == 1 and node.children[0].content == url)
            ):
                result["value"].append({"kind": "text", "value": f" ({url})"})
        return result

    return [convert(child) for child in root.children]


_DOT_FENCE = re.compile(r"^```(?:dot|graphviz)\s*\n(.*?)^```", re.S | re.M | re.I)


def describe_pdf(
    title: str, course: str, body: str | Document, *, cover: bool, profile: list[str]
) -> str:
    """The PDF as its reader sees it, for a reviewer that only gets text.

    Plain text turns a drawn diagram into source code and hides the cover, so complete work was
    rejected for lacking both. Only the names of the personal fields are told, not their values.
    """

    def figure(source: str) -> str:
        drawn = _render_graphviz_svg(source) is not None
        label = "FIGURA: diagrama ya dibujado en el PDF" if drawn else "CÓDIGO sin dibujar"
        return f"[{label}. Fuente:\n{source.strip()}\n]"

    if isinstance(body, str):
        text = _DOT_FENCE.sub(lambda match: figure(match[1]), body)
    else:
        parts = []
        for block in body:
            if isinstance(block, Table):
                parts.append("[TABLA]\n" + "\n".join(" | ".join(row) for row in block.rows))
            elif isinstance(block, Prose) and block.kind == "diagram":
                parts.append(figure(block.text))
            elif isinstance(block, Prose) and block.kind == "heading":
                parts.append(f"# {block.text}")
            else:
                parts.append(plain_document([block]))
        text = "\n\n".join(parts)
    if not cover:
        return text
    present = [line.partition(":")[0] for line in profile]
    absent = [label for label in (*LABELS.values(), "Fecha") if label not in present]
    fields = ", ".join([f"curso ({course})", f"título ({title})", *present])
    return f"[CARÁTULA en página propia con: {fields}. No lleva: {', '.join(absent)}.]\n\n{text}"


def render_draft_pdf(
    title: str,
    course: str,
    body: str | Document,
    template: PdfTemplate,
    *,
    cover: bool | None = None,
    profile: list[str] | None = None,
) -> bytes:
    document = {
        "title": title,
        "profile": profile or [],
        "course": course,
        "cover": PDF_TEMPLATES[template].cover if cover is None else cover,
        "style": template,
        "blocks": _blocks(body, template)
        if isinstance(body, str)
        else _resolve_diagrams(
            typeset(
                body,
                numbered=template in {"academico", "laboratorio", "universitaria", "latex"},
                article=template == "latex",
            )
        ),
    }
    try:
        return typst.compile(
            Path(__file__).with_name("academic.typ"),
            sys_inputs={"document": json.dumps(document, ensure_ascii=False)},
            timestamp=0,
        )
    except typst.TypstError as exc:
        raise ValueError("PDF layout failed") from exc
