"""Opt-in local OCR helper adapted from MoodleSolver ``vision.py`` (MIT License).

Supports Spanish + English via Tesseract. In quizzes it stays off unless configured; assignment
briefs use it whenever it is installed. Never writes to predictable /tmp paths.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path

MAX_OCR_PAGES = 8


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def ocr_bytes(data: bytes, *, lang: str = "spa+eng", timeout: int = 20) -> str | None:
    """Run Tesseract OCR on validated image bytes in a private temporary file."""
    if not tesseract_available():
        return None
    with tempfile.NamedTemporaryFile(prefix="ponki-ocr-", suffix=".png", delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        return ocr_file(Path(tmp.name), lang=lang, timeout=timeout)


def ocr_file(path: Path, *, lang: str = "spa+eng", timeout: int = 20) -> str | None:
    if not tesseract_available() or not path.is_file():
        return None
    cmd = ["tesseract", str(path), "stdout", "-l", lang]
    try:
        done = subprocess.run(  # noqa: S603 - fixed binary + validated temp path
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (done.stdout or "").strip()
    return text or None


def ocr_pdf(path: Path, *, lang: str = "spa+eng") -> str | None:
    """Text of a scanned PDF. ``None`` if any page could not be read: half a brief misleads."""
    if not tesseract_available():
        return None
    with tempfile.TemporaryDirectory(prefix="ponki-ocr-") as folder:
        try:
            # One page more than allowed, to tell a long document from one that fits.
            subprocess.run(  # noqa: S603 - fixed command, private folder
                [
                    *("pdftoppm", "-r", "200", "-gray", "-png"),
                    *("-l", str(MAX_OCR_PAGES + 1), str(path), f"{folder}/page"),
                ],
                capture_output=True,
                timeout=90,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        pages = sorted(Path(folder).glob("page*.png"))
        if not pages or len(pages) > MAX_OCR_PAGES:
            return None
        texts = [ocr_file(page, lang=lang, timeout=40) for page in pages]
    return "\n".join(text for text in texts if text) if all(texts) else None
