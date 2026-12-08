"""Safe image validation, anti-decompression-bomb processing, and SVG sanitization."""

import asyncio
import base64
import io
import re
from dataclasses import dataclass

from PIL import Image, ImageFile

from ponki_worker.multimodal.downloader import MediaSecurityError

# Guard against decompression bombs (40M pixels ~ 160 MB uncompressed RGBA max).
MAX_IMAGE_PIXELS = 40_000_000
MAX_DIMENSION = 4096
MAX_FILE_BYTES = 10 * 1024 * 1024

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
ImageFile.LOAD_TRUNCATED_IMAGES = False

_ALLOWED_FORMATS = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
}

_SVG_DANGEROUS = re.compile(
    r"(<script\b|<!ENTITY\b|<!DOCTYPE\b|javascript:|xlink:href\s*=\s*[\"']\s*https?:|on\w+\s*=)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ProcessedImage:
    data: bytes
    mime_type: str
    width: int | None
    height: int | None
    size_bytes: int
    sanitized_svg: str | None = None

    def to_base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    def to_data_uri(self) -> str:
        return f"data:{self.mime_type};base64,{self.to_base64()}"


def _is_svg(raw: bytes, hint_mime: str | None) -> bool:
    if hint_mime and "svg" in hint_mime.lower():
        return True
    head = raw[:512].lstrip()
    return head.startswith((b"<svg", b"<?xml")) and b"<svg" in raw[:1024].lower()


def _sanitize_svg(raw: bytes) -> ProcessedImage:
    if len(raw) > MAX_FILE_BYTES:
        raise MediaSecurityError("SVG exceeds max_bytes limit")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MediaSecurityError("SVG is not valid UTF-8") from exc
    if _SVG_DANGEROUS.search(text):
        raise MediaSecurityError("SVG contains disallowed active or external content")
    clean_bytes = text.encode("utf-8")
    return ProcessedImage(
        data=clean_bytes,
        mime_type="image/svg+xml",
        width=None,
        height=None,
        size_bytes=len(clean_bytes),
        sanitized_svg=text,
    )


def _process_raster_sync(
    raw: bytes,
    *,
    preserve_original: bool,
    max_dimension: int,
) -> ProcessedImage:
    if len(raw) > MAX_FILE_BYTES:
        raise MediaSecurityError("image exceeds max_bytes limit")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = (img.format or "").upper()
            if fmt not in _ALLOWED_FORMATS:
                raise MediaSecurityError(f"unsupported image format: {fmt or 'unknown'}")
            width, height = img.size
            if width <= 0 or height <= 0:
                raise MediaSecurityError("invalid image dimensions")
            if width * height > MAX_IMAGE_PIXELS:
                raise MediaSecurityError("image exceeds maximum pixel count")
            # Force full decode to detect corrupt/bomb payloads early.
            img.load()
            mime = _ALLOWED_FORMATS[fmt]

            if preserve_original and max(width, height) <= max_dimension:
                return ProcessedImage(
                    data=raw,
                    mime_type=mime,
                    width=width,
                    height=height,
                    size_bytes=len(raw),
                )

            if max(width, height) > max_dimension:
                resized = img.copy()
                resized.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
                out = io.BytesIO()
                save_fmt = "PNG" if fmt == "PNG" else ("WEBP" if fmt == "WEBP" else "JPEG")
                if save_fmt == "JPEG" and resized.mode not in ("RGB", "L"):
                    resized = resized.convert("RGB")
                resized.save(out, format=save_fmt)
                data = out.getvalue()
                rw, rh = resized.size
                return ProcessedImage(
                    data=data,
                    mime_type=_ALLOWED_FORMATS[save_fmt],
                    width=rw,
                    height=rh,
                    size_bytes=len(data),
                )
            return ProcessedImage(
                data=raw,
                mime_type=mime,
                width=width,
                height=height,
                size_bytes=len(raw),
            )
    except Image.DecompressionBombError as exc:
        raise MediaSecurityError("decompression bomb detected") from exc
    except MediaSecurityError:
        raise
    except Exception as exc:
        raise MediaSecurityError(f"invalid or corrupt image: {type(exc).__name__}") from exc


class MediaProcessor:
    """Offloads Pillow validation/resizing to worker threads so the event loop never blocks."""

    def __init__(
        self,
        *,
        preserve_original: bool = True,
        max_dimension: int = MAX_DIMENSION,
    ) -> None:
        self.preserve_original = preserve_original
        self.max_dimension = max_dimension

    async def process_bytes(self, raw: bytes, *, hint_mime: str | None = None) -> ProcessedImage:
        if _is_svg(raw, hint_mime):
            return await asyncio.to_thread(_sanitize_svg, raw)
        return await asyncio.to_thread(
            _process_raster_sync,
            raw,
            preserve_original=self.preserve_original,
            max_dimension=self.max_dimension,
        )

    async def process_data_uri(self, uri: str) -> ProcessedImage:
        if not uri.startswith("data:") or "," not in uri:
            raise MediaSecurityError("invalid data URI")
        header, payload = uri.split(",", 1)
        meta = header[5:]
        mime = meta.split(";", 1)[0].strip().lower() or "application/octet-stream"
        if ";base64" in meta.lower():
            try:
                raw = base64.b64decode(payload, validate=True)
            except ValueError as exc:
                raise MediaSecurityError("invalid base64 image data") from exc
        else:
            raw = payload.encode("utf-8")
        return await self.process_bytes(raw, hint_mime=mime)
