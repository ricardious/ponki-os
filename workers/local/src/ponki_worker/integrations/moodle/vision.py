"""Opt-in local OCR helper adapted from MoodleSolver ``vision.py`` (MIT License).

Disabled by default. Supports Spanish + English via Tesseract only when explicitly
configured for experimental OCR benchmarks. Never writes to predictable /tmp paths.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path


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
