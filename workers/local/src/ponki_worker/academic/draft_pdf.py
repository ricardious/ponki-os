"""Deterministic layout for owner-requested assignment PDFs."""

import json
import re
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import typst

PdfTemplate = Literal[
    "minimalista",
    "word",
    "academico",
    "laboratorio",
    "ejercicios",
    "universitaria",
    "latex",
    "informe",
]


@dataclass(frozen=True)
class SimpleLayout:
    accent: str
    margin: int
    width: int
    leading: int


@dataclass(frozen=True)
class PdfStyle:
    structure: str
    layout: SimpleLayout | None = None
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
        SimpleLayout("0.12 0.22 0.36", 64, 82, 16),
    ),
    "laboratorio": PdfStyle(
        "Organiza en objetivos, procedimiento, resultados y conclusiones.",
        SimpleLayout("0.08 0.33 0.31", 54, 86, 15),
    ),
    "ejercicios": PdfStyle(
        "Enumera los problemas y separa desarrollo y respuesta.",
        SimpleLayout("0.30 0.22 0.39", 60, 84, 17),
    ),
}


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


def _blocks(body: str, template: PdfTemplate) -> list[dict]:
    blocks = []
    section = 0
    rows: list[list[str]] = []
    for raw in body.splitlines():
        line = raw.strip().replace("**", "")
        if line.count("|") >= 2:
            cells = [part.strip() for part in line.strip("|").split("|")]
            if all(re.fullmatch(r"[:-]+", cell) for cell in cells):
                continue
            if 2 <= len(cells) <= 8:
                if not rows or len(rows[0]) != len(cells):
                    rows = []
                    blocks.append({"kind": "table", "value": rows})
                rows.append(cells)
                continue
        rows = []
        if not line:
            continue
        if match := re.match(r"^#{1,6}\s+(.+)", line):
            name = match[1]
            if template not in ("informe", "minimalista", "word") and not (
                template == "latex" and name.lower() == "resumen"
            ):
                section += 1
                if not re.match(r"^\d+[.)]?\s", name):
                    name = f"{section}. {name}"
            blocks.append({"kind": "heading", "value": name})
        else:
            blocks.append({"kind": "paragraph", "value": line})
    return blocks


def render_draft_pdf(
    title: str,
    course: str,
    body: str,
    template: PdfTemplate,
    *,
    cover: bool | None = None,
    profile: list[str] | None = None,
) -> bytes:
    style = PDF_TEMPLATES[template].layout
    if cover is None:
        cover = PDF_TEMPLATES[template].cover
    if style is None:
        document = {
            "title": title,
            "profile": profile or [],
            "course": course,
            "cover": cover,
            "style": template,
            "blocks": _blocks(body, template),
        }
        try:
            return typst.compile(
                Path(__file__).with_name("academic.typ"),
                sys_inputs={"document": json.dumps(document, ensure_ascii=False)},
                timestamp=0,
            )
        except typst.TypstError as exc:
            raise ValueError("PDF layout failed") from exc
    left = style.margin
    right = 612 - left
    pages: list[list[str]] = []
    page: list[str] = []
    y = 0
    section = 0
    in_table = False

    def text(
        value: str,
        x: float,
        baseline: int,
        size: int = 10,
        *,
        bold: bool = False,
        accent: bool = False,
    ) -> None:
        color = style.accent if accent else "0.14 0.16 0.20"
        page.append(
            f"BT {color} rg /F{2 if bold else 1} {size} Tf {x:.1f} {baseline} Td "
            f"({pdf_escape(value)}) Tj ET"
        )

    def rule(baseline: int, *, table: bool = False) -> None:
        color = "0.77 0.80 0.83" if table else style.accent
        page.append(f"{color} RG 0.6 w {left} {baseline} m {right} {baseline} l S")

    def start_page() -> None:
        nonlocal page, y
        page = []
        pages.append(page)
        text(course[:82], left, 753, 9, accent=True)
        rule(741)
        rule(53)
        text(f"Página {len(pages)}", right - 49, 37, 9, accent=True)
        y = 713

    def ensure_space(height: int) -> None:
        if y - height < 65:
            start_page()

    start_page()
    if cover:
        y = 490
    for line in textwrap.wrap(title, width=41):
        ensure_space(27)
        text(line, left, y, 20, bold=True, accent=True)
        y -= 27
    for field in profile or []:
        for entry in textwrap.wrap(field, width=48):
            ensure_space(15)
            text(entry, left, y, 10)
            y -= 15
    if cover:
        start_page()
    else:
        y -= 15

    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            in_table = False
            y -= 7
            continue
        heading = re.match(r"^#{1,6}\s+(.+)", line)
        if heading:
            in_table = False
            if section:
                y -= 5
            section += 1
            name = heading[1].replace("**", "")
            if template != "ejercicios" and not re.match(r"^\d+[.)]\s", name):
                name = f"{section}. {name}"
            for entry in textwrap.wrap(name, width=style.width - 14):
                ensure_space(style.leading * 2)
                text(entry, left, y, 13, bold=True, accent=True)
                y -= style.leading + 3
            continue
        if line.count("|") >= 2:
            cells = [cell.strip().replace("**", "") for cell in line.strip("|").split("|")]
            if all(re.fullmatch(r"[:-]+", cell) for cell in cells):
                continue
            if 2 <= len(cells) <= 6:
                widths = [
                    textwrap.wrap(cell, max(8, style.width // len(cells) - 4)) or [""]
                    for cell in cells
                ]
                for row in range(max(map(len, widths))):
                    ensure_space(style.leading)
                    for column, cell in enumerate(widths):
                        x = left + 4 + column * (right - left) / len(cells)
                        text(
                            cell[row] if row < len(cell) else "",
                            x,
                            y,
                            9,
                            bold=not in_table,
                        )
                    y -= style.leading
                rule(y + style.leading - 4, table=True)
                in_table = True
                continue
        in_table = False
        for entry in textwrap.wrap(line.replace("**", ""), width=style.width):
            ensure_space(style.leading)
            text(entry, left, y)
            y -= style.leading
    return encode_pdf(pages)
