"""Page-by-page text of one PDF, extracted locally with poppler.

A class transcript is also a Document: each "page" is a stretch of minutes (``labels``).
"""

import hashlib
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from ponki_worker.errors import ConfigurationError

MAX_PDF_BYTES = 50 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MIN_PAGE_CHARS = 40
MIN_QUOTE_CHARS = 15
PART_PAGES = 6  # a class longer than 60 min is read in parts


@dataclass(frozen=True, slots=True)
class Document:
    name: str
    sha256: str
    pages: tuple[str, ...]
    labels: tuple[str, ...] = ()  # set for transcripts: one time span per page

    @property
    def is_transcript(self) -> bool:
        return bool(self.labels)

    def where(self, page: int) -> str:
        """How a citation points into the source."""
        if self.labels and 1 <= page <= len(self.labels):
            return f"min {self.labels[page - 1]}"
        return f"p. {page}"

    @property
    def poor_pages(self) -> list[int]:
        """Pages whose content is probably an image."""
        return [n for n, text in enumerate(self.pages, 1) if len(normalize(text)) < MIN_PAGE_CHARS]

    def has_quote(self, page: int, quote: str) -> bool:
        wanted = normalize(quote)
        return (
            len(wanted) >= MIN_QUOTE_CHARS
            and 1 <= page <= len(self.pages)
            and wanted in normalize(self.pages[page - 1])
        )


def split(document: Document, size: int = PART_PAGES) -> list[tuple[int, Document]]:
    """Even parts of a long class, each with the page offset it starts at. PDFs stay whole."""
    total = len(document.pages)
    if not document.is_transcript or total <= size:
        return [(0, document)]
    count = -(-total // size)
    per = -(-total // count)
    parts = []
    for start in range(0, total, per):
        end = min(start + per, total)
        digest = hashlib.sha256(f"{document.sha256}:{start}:{end}".encode()).hexdigest()
        part = Document(
            document.name, digest, document.pages[start:end], document.labels[start:end]
        )
        parts.append((start, part))
    return parts


def normalize(text: str) -> str:
    """Ignore case, spacing and hyphenation; keep every other symbol."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.translate({0x201C: '"', 0x201D: '"', 0x2018: "'", 0x2019: "'"})
    return re.sub("[\\s\\-\\u00ad\\u2010-\\u2015]+", "", text)


def read_pdf(path: Path) -> Document:
    try:
        with path.open("rb") as fh:
            data = fh.read(MAX_PDF_BYTES + 1)
    except OSError as exc:
        raise ConfigurationError(f"cannot read the PDF: {type(exc).__name__}") from None
    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise ConfigurationError("not a PDF, or larger than 50 MiB")
    try:
        done = subprocess.run(
            ["pdftotext", "-enc", "UTF-8", "-", "-"],  # noqa: S607 - system poppler
            input=data,
            capture_output=True,
            timeout=60,
            check=True,
        )
    except FileNotFoundError:
        raise ConfigurationError("pdftotext not found; install poppler-utils") from None
    except subprocess.SubprocessError:
        raise ConfigurationError("the PDF text could not be extracted") from None
    pages = tuple(done.stdout.decode("utf-8", "replace").split("\f")[:-1])
    document = Document(path.name, hashlib.sha256(data).hexdigest(), pages)
    if len(document.poor_pages) == len(pages):
        raise ConfigurationError("this PDF has no text (scanned images are not supported)")
    if sum(map(len, pages)) > MAX_TEXT_CHARS:
        raise ConfigurationError("too much text for one run; split the PDF")
    return document
