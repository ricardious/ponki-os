"""Text a person cannot see but a model does: white, tiny, transparent or covered (ADR-0030).

The author may have an honest reason, so callers report what they find and never remove it.
"""

import html
import io
import re
import subprocess
import zipfile
from collections.abc import Iterable, Iterator
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import PreformattedString
from PIL import Image, ImageColor, UnidentifiedImageError

from ponki_worker.errors import ConfigurationError
from ponki_worker.untrusted import EXCERPT_CHARS, visible

MAX_PAGES = 60
RENDER_PIXELS = 1400  # long side of a page, about 120 dpi on A4
MIN_CONTRAST = 24  # of 255, in the channel that differs most
MIN_POINTS = 2.5
WHITE = (255, 255, 255)
UNCHECKED = "no pude comprobar si tiene texto oculto"

type Rgb = tuple[int, int, int]


def _excerpt(parts: Iterable[str]) -> str:
    """One readable fragment, or ``""`` when it is only a stray character or word."""
    text = " ".join(visible(" ".join(parts)).split())
    return text[:EXCERPT_CHARS] if len(re.findall(r"\w{2,}", text)) >= 2 else ""


def hidden_in(name: str, data: bytes) -> str:
    """Hidden text of an attachment, by file type. Raises ConfigurationError if unreadable."""
    suffix = name.lower().rpartition(".")[2]
    if suffix == "pdf":
        return hidden_pdf(data)
    if suffix == "docx":
        return hidden_docx(data)
    if suffix in ("html", "htm"):
        return hidden_html(data.decode("utf-8", "replace"))
    return ""


def notice(name: str, data: bytes) -> str:
    """What to tell the owner about one file. A failed check is reported, not taken as clean."""
    try:
        found = hidden_in(name, data)
    except ConfigurationError:
        return f"{name}: {UNCHECKED}"
    return f"{name}: «{found}»" if found else ""


# ---------------------------------------------------------------- PDF


def _poppler(command: list[str], data: bytes) -> bytes:
    try:
        return subprocess.run(  # noqa: S603 - fixed poppler commands, input on stdin
            command, input=data, capture_output=True, timeout=60, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise ConfigurationError("the PDF could not be checked for hidden text") from None


_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
_WORD = re.compile(
    r'<word xMin="(-?[\d.]+)" yMin="(-?[\d.]+)" xMax="(-?[\d.]+)" yMax="(-?[\d.]+)">(.*?)</word>',
    re.S,
)


def hidden_pdf(data: bytes) -> str:
    """Compare the text layer with the rendered page.

    Judging by colour alone would flag every white title on a dark slide, and miss text under a
    rectangle. A word is hidden when nothing stands out where it should be. The invisible text
    layer of a scanned page is fine: the scan itself shows the word.
    """
    layout = _poppler(["pdftotext", "-bbox", "-enc", "UTF-8", "-", "-"], data).decode(
        "utf-8", "replace"
    )
    pages = _PAGE.findall(layout)
    if len(pages) > MAX_PAGES:
        raise ConfigurationError("too many pages to check for hidden text")
    hidden: list[str] = []
    for number, (width, height, body) in enumerate(pages, 1):
        words = [
            (tuple(map(float, box)), html.unescape(text))
            for *box, text in _WORD.findall(body)
            if any(char.isalnum() for char in text)
        ]
        if not words:
            continue
        image = _render(data, number)
        sx, sy = image.width / float(width), image.height / float(height)
        hidden += [
            text
            for (x0, y0, x1, y1), text in words
            if y1 - y0 < MIN_POINTS or _blank(image, x0 * sx, y0 * sy, x1 * sx, y1 * sy)
        ]
    return _excerpt(hidden)


def _render(data: bytes, page: int) -> Image.Image:
    number = str(page)
    command = ["pdftoppm", "-f", number, "-l", number, "-scale-to", str(RENDER_PIXELS), "-"]
    try:
        return Image.open(io.BytesIO(_poppler(command, data))).convert("RGB")
    except (UnidentifiedImageError, OSError):
        raise ConfigurationError("the PDF could not be checked for hidden text") from None


def _blank(image: Image.Image, x0: float, y0: float, x1: float, y1: float) -> bool:
    margin = (y1 - y0) * 0.2  # neighbouring lines and rules touch the edges of the box
    left, top = max(0, int(x0)), max(0, int(y0 + margin))
    right, bottom = min(image.width, int(x1) + 1), min(image.height, int(y1 - margin) + 1)
    if right <= left or bottom <= top:
        return True  # outside the page
    extrema = image.crop((left, top, right, bottom)).getextrema()
    return max(high - low for low, high in extrema) < MIN_CONTRAST


# ---------------------------------------------------------------- HTML


_SIZE = re.compile(r"(-?[\d.]+)\s*(px|pt|r?em|%)?")
_MIN_SIZE = {"px": 3.0, "pt": 2.5, "em": 0.2, "rem": 0.2, "%": 20.0, "": 3.0}
_FAR = re.compile(r"(?:^|;)(?:left|top|right|text-indent|margin-left|margin-top):-\d{3,}")


def _style(tag: Tag) -> dict[str, str]:
    pairs = (part.partition(":") for part in str(tag.get("style") or "").lower().split(";"))
    style = {k.strip(): v.replace("!important", "").strip() for k, _, v in pairs if v}
    if tag.name == "font" and tag.get("color"):
        style.setdefault("color", str(tag["color"]))
    if tag.get("bgcolor"):
        style.setdefault("background-color", str(tag["bgcolor"]))
    return style


def _rgb(value: str) -> Rgb | None:
    value = re.sub(r"rgba\(([^,]+,[^,]+,[^,]+),[^)]*\)", r"rgb(\1)", value)
    try:
        return ImageColor.getrgb(value)[:3]
    except ValueError:
        return None


def _transparent(value: str) -> bool:
    return value == "transparent" or bool(re.fullmatch(r"rgba\(.*,\s*0?\.?0*\s*\)", value))


def _alike(one: Rgb, other: Rgb) -> bool:
    return max(abs(a - b) for a, b in zip(one, other, strict=True)) < MIN_CONTRAST


def hidden_html(source: str) -> str:
    """Only inline styles matter: Moodle strips style sheets from what teachers write."""
    if "<" not in source:
        return ""
    soup = BeautifulSoup(source, "html.parser")
    return _excerpt(
        str(node)
        for node in soup.find_all(string=True)
        if node.strip()
        and isinstance(node, NavigableString)
        and not isinstance(node, PreformattedString)
        and _unseen(node)
    )


def _unseen(node: NavigableString) -> bool:
    color = background = size = None
    for tag in node.parents:
        if tag.name in ("script", "style", "template", "title"):
            return False  # never reaches a prompt as text
        style = _style(tag)
        if (
            tag.has_attr("hidden")
            or style.get("display") == "none"
            or style.get("visibility") == "hidden"
            or re.fullmatch(r"0?\.?0+%?", style.get("opacity", "1"))
            or _FAR.search(";".join(f"{k}:{v}" for k, v in style.items()))
        ):
            return True
        color = color or style.get("color")
        background = background or style.get("background-color") or style.get("background")
        size = size or style.get("font-size")
    if size and (match := _SIZE.fullmatch(size)) and float(match[1]) < _MIN_SIZE[match[2] or ""]:
        return True
    if not color:
        return False
    if _transparent(color):
        return True
    ink = _rgb(color)
    paper = _rgb(background) if background and not _transparent(background) else WHITE
    # An image or gradient behind the text cannot be judged from here.
    return ink is not None and paper is not None and _alike(ink, paper)


# ---------------------------------------------------------------- Word


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MAX_XML = 8 * 1024 * 1024
_MIN_HALF_POINTS = 5


def hidden_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > _MAX_XML:
                raise ConfigurationError("the document is too large to check")
            root = ET.fromstring(archive.read(info))  # noqa: S314 - no external entities
    except (zipfile.BadZipFile, KeyError, OSError, ET.ParseError):
        raise ConfigurationError("the document could not be checked for hidden text") from None
    page = _hex(root.find(f"{_W}background"), "color") or WHITE
    return _excerpt(_unseen_runs(root, page))


def _hex(element: ET.Element | None, attribute: str) -> Rgb | None:
    value = element.get(f"{_W}{attribute}", "") if element is not None else ""
    return _rgb(f"#{value}") if re.fullmatch(r"[0-9A-Fa-f]{6}", value) else None


def _unseen_runs(element: ET.Element, paper: Rgb | None) -> Iterator[str]:
    """Walk the document keeping the shading behind the text; ``None`` means unknown."""
    for child in element:
        behind = paper
        if child.tag == f"{_W}tbl":
            # The header colours of a table style live elsewhere, so white text may be visible.
            behind = None if child.find(f"{_W}tblPr/{_W}tblStyle") is not None else paper
        elif child.tag == f"{_W}txbxContent":
            behind = None  # the fill belongs to the shape
        for properties in ("tcPr", "pPr"):
            behind = _hex(child.find(f"{_W}{properties}/{_W}shd"), "fill") or behind
        if child.tag != f"{_W}r":
            yield from _unseen_runs(child, behind)
            continue
        style = child.find(f"{_W}rPr")
        text = "".join(node.text or "" for node in child.findall(f"{_W}t"))
        if style is not None and text.strip() and _unseen_style(style, behind):
            yield text
        yield from _unseen_runs(child, behind)


def _unseen_style(style: ET.Element, paper: Rgb | None) -> bool:
    vanish = style.find(f"{_W}vanish")
    if vanish is not None and vanish.get(f"{_W}val", "1") not in ("0", "false", "off"):
        return True
    size = style.find(f"{_W}sz")
    points = size.get(f"{_W}val", "") if size is not None else ""
    if points.isdigit() and int(points) < _MIN_HALF_POINTS:
        return True
    if style.find(f"{_W}highlight") is not None:
        return False
    paper = _hex(style.find(f"{_W}shd"), "fill") or paper
    ink = _hex(style.find(f"{_W}color"), "val")
    return ink is not None and paper is not None and _alike(ink, paper)
