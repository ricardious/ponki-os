"""Briefs that are photos or scans, read with the real Tesseract."""

import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from ponki_worker.academic import autosubmit
from ponki_worker.academic.handson import needs
from ponki_worker.integrations.moodle import vision

needs_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None or shutil.which("pdftoppm") is None,
    reason="tesseract or poppler is missing",
)
LINES = [
    "Tarea 3: implementar la historia de usuario",
    "Entregar el enlace al repositorio público",
    "y tres capturas de pantalla del proyecto.",
]


def _page(*lines: str) -> Image.Image:
    page = Image.new("L", (1700, 700), 255)
    for n, text in enumerate(lines):
        ImageDraw.Draw(page).text((90, 90 + n * 110), text, fill=0, font=ImageFont.load_default(52))
    return page


def _bytes(kind: str, *pages: Image.Image) -> bytes:
    out = io.BytesIO()
    extra = {"save_all": True, "append_images": pages[1:]} if kind == "PDF" else {}
    pages[0].save(out, kind, resolution=200, **extra)
    return out.getvalue()


class _Moodle:
    def __init__(self, data: bytes) -> None:
        self.data = data

    async def download(self, _url, dest, **_):
        dest.write_bytes(self.data)


def _brief(monkeypatch, name: str, data: bytes):
    async def inspect(*_args, **_kwargs):
        files = [{"filename": name, "fileurl": "https://uedi.example/webservice/x", "filesize": 0}]
        return autosubmit.LiveAssignmentInfo.__new__(autosubmit.LiveAssignmentInfo), files

    async def live(*args, **kwargs):
        info, files = await inspect()
        for field, value in {"intro": "Ver adjunto", "intro_attachments": files}.items():
            setattr(info, field, value)
        info.intro_images = []
        return info

    monkeypatch.setattr(autosubmit, "inspect_live_assignment", live)
    return autosubmit.read_brief(_Moodle(data), 7, 1)


@needs_tesseract
@pytest.mark.parametrize("name", ["consigna.pdf", "consigna.png"])
async def test_a_scanned_or_photographed_brief_is_understood(monkeypatch, name):
    page = _page(*LINES)
    data = _bytes("PDF" if name.endswith("pdf") else "PNG", page)
    text, readable = await _brief(monkeypatch, name, data)
    assert readable
    assert needs(text)[:2] == ["un repositorio", "capturas de pantalla"]


@needs_tesseract
async def test_a_page_that_cannot_be_read_is_not_hidden(monkeypatch):
    _, readable = await _brief(monkeypatch, "c.pdf", _bytes("PDF", _page(*LINES), _page()))
    assert not readable


async def test_without_tesseract_the_brief_counts_as_unread(monkeypatch):
    monkeypatch.setattr(vision, "tesseract_available", lambda: False)
    monkeypatch.setattr(autosubmit, "tesseract_available", lambda: False)
    for name, kind in (("c.pdf", "PDF"), ("c.png", "PNG")):
        _, readable = await _brief(monkeypatch, name, _bytes(kind, _page(*LINES)))
        assert not readable


@needs_tesseract
async def test_scans_never_feed_an_unattended_draft():
    files = [{"filename": "c.pdf", "fileurl": "https://uedi.example/webservice/x", "filesize": 0}]
    client = _Moodle(_bytes("PDF", _page(*LINES)))
    assert (await autosubmit._read_intro_media(client, files))[2] == 0
    texts, _, read = await autosubmit._read_intro_media(client, files, ocr=True)
    assert read == 1
    assert texts[0][1].startswith(autosubmit.OCR_NOTE)
