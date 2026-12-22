"""Safe stdlib OOXML (.docx) reader, in-place template filler, and minimal generator.

Operates directly on ``word/document.xml`` inside the original ``.docx`` ZIP archive so that
headers, footers, university logos (``word/media/*``), themes, styles, margins, borders, and
untouched paragraphs or table cells remain byte-for-byte intact.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from ponki_worker.errors import PonkiError

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
W = f"{{{W_NS}}}"
XML_SPACE = f"{{{XML_NS}}}space"

MAX_DOCX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_DOCX_XML_BYTES = 16 * 1024 * 1024
MAX_DOCX_SLOTS = 250


class DocxTemplateError(PonkiError):
    """Invalid, oversized, or unreadable OOXML .docx archive."""


@dataclass(frozen=True, slots=True)
class DocxSlot:
    slot_id: str
    kind: str  # "paragraph" | "cell"
    text: str


def _register_namespaces(xml_bytes: bytes) -> None:
    """Preserve all XML namespace prefixes declared in the original document.xml."""
    try:
        for _event, (prefix, uri) in ET.iterparse(  # noqa: S314
            io.BytesIO(xml_bytes), events=("start-ns",)
        ):
            if prefix:
                ET.register_namespace(prefix, uri)
    except ET.ParseError:
        pass
    ET.register_namespace("w", W_NS)


def _read_document_xml(data: bytes) -> bytes:
    if not data or len(data) > MAX_DOCX_ARCHIVE_BYTES:
        raise DocxTemplateError("El archivo .docx es inválido o supera el tamaño permitido.")
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            info = zf.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise DocxTemplateError("El archivo .docx es demasiado complejo para procesarlo.")
            xml_bytes = zf.read(info)
            if len(xml_bytes) > MAX_DOCX_XML_BYTES:
                raise DocxTemplateError("El archivo .docx es demasiado complejo para procesarlo.")
            return xml_bytes
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise DocxTemplateError("No pude leer el archivo .docx.") from exc


def _paragraph_text(p_el: ET.Element) -> str:
    parts: list[str] = []
    for node in p_el.iter():
        if node.tag == f"{W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag == f"{W}br":
            parts.append("\n")
    return "".join(parts)


def _cell_text(tc_el: ET.Element) -> str:
    paras = [_paragraph_text(p) for p in tc_el.findall(f"{W}p")]
    return "\n".join(paras).strip()


def _iter_slots(body: ET.Element) -> list[tuple[str, str, ET.Element]]:
    """Yield ordered (slot_id, kind, element) for top-level paragraphs and table cells."""
    slots: list[tuple[str, str, ET.Element]] = []
    p_idx = 0
    t_idx = 0
    for child in list(body):
        if child.tag == f"{W}p":
            slots.append((f"P{p_idx}", "paragraph", child))
            p_idx += 1
        elif child.tag == f"{W}tbl":
            for r_idx, tr in enumerate(child.findall(f"{W}tr")):
                for c_idx, tc in enumerate(tr.findall(f"{W}tc")):
                    slots.append((f"T{t_idx}R{r_idx}C{c_idx}", "cell", tc))
            t_idx += 1
    return slots


def inspect_docx_slots(data: bytes) -> list[DocxSlot]:
    """Return ordered slot descriptors (paragraphs and table cells) from a .docx file."""
    xml_bytes = _read_document_xml(data)
    try:
        root = ET.fromstring(xml_bytes)  # noqa: S314 - stdlib ElementTree ignores external entities
    except ET.ParseError as exc:
        raise DocxTemplateError("El XML interno del .docx no es válido.") from exc
    body = root.find(f"{W}body")
    if body is None:
        raise DocxTemplateError("El .docx no contiene un cuerpo de documento válido.")
    out: list[DocxSlot] = []
    for slot_id, kind, el in _iter_slots(body)[:MAX_DOCX_SLOTS]:
        text = _paragraph_text(el).strip() if kind == "paragraph" else _cell_text(el)
        out.append(DocxSlot(slot_id=slot_id, kind=kind, text=text))
    return out


def extract_docx_text(data: bytes) -> str:
    """Extract readable plain text from paragraphs and tables of a .docx file."""
    slots = inspect_docx_slots(data)
    lines = [slot.text for slot in slots if slot.text]
    return "\n".join(lines).strip()


def format_docx_slots_for_prompt(data: bytes, *, max_chars: int = 12_000) -> str:
    """Render numbered template slots so an AI can return exact in-place ``template_fills``."""
    slots = inspect_docx_slots(data)
    lines: list[str] = []
    total = 0
    for slot in slots:
        display = slot.text if slot.text else "(vacío)"
        line = f"[{slot.slot_id}] {display}"
        if total + len(line) + 1 > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def _set_paragraph_text_preserving_style(p_el: ET.Element, new_text: str) -> None:
    """Replace paragraph text while preserving ``w:pPr`` and the first run's ``w:rPr``."""
    p_pr = p_el.find(f"{W}pPr")
    first_r_pr: ET.Element | None = None
    for run in p_el.findall(f"{W}r"):
        r_pr = run.find(f"{W}rPr")
        if r_pr is not None:
            first_r_pr = ET.fromstring(ET.tostring(r_pr, encoding="utf-8"))  # noqa: S314
            break

    # Remove existing runs / hyperlinks while keeping paragraph properties intact.
    for child in list(p_el):
        if child is not p_pr:
            p_el.remove(child)

    run_el = ET.SubElement(p_el, f"{W}r")
    if first_r_pr is not None:
        run_el.append(first_r_pr)
    lines = new_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for idx, segment in enumerate(lines):
        if idx > 0:
            ET.SubElement(run_el, f"{W}br")
        t_el = ET.SubElement(run_el, f"{W}t")
        t_el.set(XML_SPACE, "preserve")
        t_el.text = segment


def _set_cell_text_preserving_style(tc_el: ET.Element, new_text: str) -> None:
    """Fill a table cell's first paragraph preserving ``w:tcPr``, ``w:pPr``, and ``w:rPr``."""
    paragraphs = tc_el.findall(f"{W}p")
    if not paragraphs:
        first_p = ET.SubElement(tc_el, f"{W}p")
    else:
        first_p = paragraphs[0]
        # Clear any extra empty/placeholder paragraphs in the same cell without touching tcPr.
        for extra_p in paragraphs[1:]:
            tc_el.remove(extra_p)
    _set_paragraph_text_preserving_style(first_p, new_text)


def fill_docx_template(original_data: bytes, fills: dict[str, str]) -> bytes:
    """Apply in-place slot fills to an existing .docx template, preserving all styling/media."""
    if not fills:
        raise DocxTemplateError("No se proporcionaron campos para rellenar en la plantilla .docx.")
    xml_bytes = _read_document_xml(original_data)
    _register_namespaces(xml_bytes)
    try:
        root = ET.fromstring(xml_bytes)  # noqa: S314
    except ET.ParseError as exc:
        raise DocxTemplateError("El XML interno del .docx no es válido.") from exc
    body = root.find(f"{W}body")
    if body is None:
        raise DocxTemplateError("El .docx no contiene un cuerpo de documento válido.")

    slot_map = {slot_id: (kind, el) for slot_id, kind, el in _iter_slots(body)}
    applied = 0
    for slot_id, raw_val in fills.items():
        target = slot_map.get(slot_id)
        if target is None:
            continue
        kind, el = target
        text_val = str(raw_val)
        if kind == "paragraph":
            _set_paragraph_text_preserving_style(el, text_val)
        else:
            _set_cell_text_preserving_style(el, text_val)
        applied += 1

    if applied == 0:
        raise DocxTemplateError("Ningún identificador de campo coincidió con la plantilla .docx.")

    updated_xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(original_data), "r") as zin,
        zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename == "word/document.xml":
                zout.writestr(item.filename, updated_xml)
            else:
                zout.writestr(item, zin.read(item.filename))
    return out.getvalue()


def render_simple_docx(title: str, body: str) -> bytes:
    """Generate a clean, valid minimal OOXML .docx when no template file was provided."""
    paragraphs: list[str] = []
    clean_title = title.strip()
    if clean_title:
        paragraphs.append(
            "<w:p><w:r><w:rPr><w:b/><w:sz w:val='32'/></w:rPr>"
            f"<w:t xml:space='preserve'>{xml_escape(clean_title)}</w:t></w:r></w:p>"
        )
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        paragraphs.append(
            f"<w:p><w:r><w:t xml:space='preserve'>{xml_escape(line)}</w:t></w:r></w:p>"
        )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}">'
        f"<w:body>{''.join(paragraphs)}"
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/>'
        "</w:sectPr></w:body></w:document>"
    ).encode()
    content_types = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        b'<Default Extension="rels" '
        b'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        b'<Default Extension="xml" ContentType="application/xml"/>'
        b'<Override PartName="/word/document.xml" '
        b'ContentType="application/vnd.openxmlformats-officedocument.'
        b'wordprocessingml.document.main+xml"/>'
        b"</Types>"
    )
    rels = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" '
        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        b'relationships/officeDocument" '
        b'Target="word/document.xml"/>'
        b"</Relationships>"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
    return out.getvalue()
