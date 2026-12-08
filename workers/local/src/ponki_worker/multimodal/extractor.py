"""Ordered 6-step multimodal extraction pipeline for Moodle questions (ADR-0027).

Order of preference:
1. Original embedded/cached images (preserved resolution).
2. Authenticated session download via SafeMediaDownloader (SSRF-protected).
3. Inline base64 / data URI images (including rendered <canvas> captures).
4. SVG (sanitized) & mathematical formulas (MathJax / MathML / LaTeX).
5. Localized element screenshot fallback (when URL/canvas extraction fails).
6. Full question screenshot fallback (only when enabled and earlier stages fail).

OCR is NEVER enabled silently; it runs only when explicitly opted-in.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ponki_contracts.benchmarks import ContentBlock, QuestionOption
from ponki_worker.multimodal.cache import CachedAsset, MediaCache
from ponki_worker.multimodal.downloader import MediaSecurityError, SafeMediaDownloader
from ponki_worker.multimodal.processor import MediaProcessor

ScreenshotFn = Callable[[str | None], Awaitable[bytes | None]]
OcrFn = Callable[[bytes], str | None]


@dataclass(slots=True)
class MultimodalStats:
    download_ms: float = 0.0
    processing_ms: float = 0.0
    image_count: int = 0
    image_bytes: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    warnings: list[str] = field(default_factory=list)


class MultimodalPipeline:
    """Resolves raw extracted image/formula blocks into validated local cached assets."""

    def __init__(
        self,
        cache: MediaCache,
        downloader: SafeMediaDownloader | None = None,
        processor: MediaProcessor | None = None,
        *,
        enabled: bool = True,
        screenshot_fallback: bool = True,
        ocr_enabled: bool = False,
        ocr_fn: OcrFn | None = None,
    ) -> None:
        self.cache = cache
        self.downloader = downloader
        self.processor = processor or MediaProcessor()
        self.enabled = enabled
        self.screenshot_fallback = screenshot_fallback
        self.ocr_enabled = ocr_enabled
        self.ocr_fn = ocr_fn

    async def enrich_blocks(
        self,
        blocks: list[ContentBlock],
        *,
        screenshot_fn: ScreenshotFn | None = None,
        selector_hint: str | None = None,
    ) -> tuple[list[ContentBlock], MultimodalStats]:
        stats = MultimodalStats()
        if not self.enabled:
            return [b for b in blocks if b.type != "image"], stats

        # Zero-overhead fast path for text-only questions/options: no cache or I/O work.
        image_indices = [idx for idx, blk in enumerate(blocks) if blk.type == "image"]
        if not image_indices:
            return list(blocks), stats

        hits_before = self.cache.hits
        misses_before = self.cache.misses

        async def _resolve_one(
            blk: ContentBlock,
        ) -> tuple[ContentBlock | None, str | None, MultimodalStats]:
            local_stats = MultimodalStats()
            updated, extra_text = await self._resolve_image_block(
                blk,
                stats=local_stats,
                screenshot_fn=screenshot_fn,
                selector_hint=selector_hint,
            )
            return updated, extra_text, local_stats

        if len(image_indices) == 1:
            results = [await _resolve_one(blocks[image_indices[0]])]
        else:
            results = list(
                await asyncio.gather(*(_resolve_one(blocks[idx]) for idx in image_indices))
            )

        by_idx = dict(zip(image_indices, results, strict=True))
        resolved: list[ContentBlock] = []
        for idx, block in enumerate(blocks):
            if idx not in by_idx:
                resolved.append(block)
                continue
            updated, extra_text, st = by_idx[idx]
            stats.download_ms += st.download_ms
            stats.processing_ms += st.processing_ms
            stats.image_count += st.image_count
            stats.image_bytes += st.image_bytes
            stats.warnings.extend(st.warnings)
            if updated is not None:
                resolved.append(updated)
            if extra_text:
                resolved.append(ContentBlock(type="text", value=extra_text))

        stats.cache_hits = self.cache.hits - hits_before
        stats.cache_misses = self.cache.misses - misses_before
        return resolved, stats

    async def enrich_options(
        self,
        options: list[QuestionOption],
        *,
        screenshot_fn: ScreenshotFn | None = None,
    ) -> tuple[list[QuestionOption], MultimodalStats]:
        total = MultimodalStats()
        if not options or not any(blk.type == "image" for opt in options for blk in opt.content):
            return list(options), total

        async def _enrich_opt(
            opt: QuestionOption,
        ) -> tuple[QuestionOption, MultimodalStats]:
            new_blocks, st = await self.enrich_blocks(
                opt.content,
                screenshot_fn=screenshot_fn,
                selector_hint=f"option:{opt.id}",
            )
            return QuestionOption(id=opt.id, option_key=opt.option_key, content=new_blocks), st

        pairs = await asyncio.gather(*(_enrich_opt(opt) for opt in options))
        enriched: list[QuestionOption] = []
        for opt_out, st in pairs:
            enriched.append(opt_out)
            total.download_ms += st.download_ms
            total.processing_ms += st.processing_ms
            total.image_count += st.image_count
            total.image_bytes += st.image_bytes
            total.cache_hits += st.cache_hits
            total.cache_misses += st.cache_misses
            total.warnings.extend(st.warnings)
        return enriched, total

    async def _resolve_image_block(
        self,
        block: ContentBlock,
        *,
        stats: MultimodalStats,
        screenshot_fn: ScreenshotFn | None,
        selector_hint: str | None,
    ) -> tuple[ContentBlock | None, str | None]:
        src = block.value.strip()
        if not src:
            return None, None

        # Step 1: already cached by asset_id or URL
        if block.asset_id and (found := self.cache.read_bytes(block.asset_id)) is not None:
            _, asset = found
            return self._to_block(asset), None

        cached = self.cache.get_by_url(src) if src.startswith(("http://", "https://")) else None
        if cached is not None:
            stats.image_count += 1
            stats.image_bytes += cached.size_bytes
            return self._to_block(cached), None

        raw: bytes | None = None
        mime_hint: str | None = block.mime_type

        # Step 2: authenticated download for http(s) URLs
        if src.startswith(("http://", "https://")) and self.downloader is not None:
            t0 = time.monotonic()
            try:
                dl = await self.downloader.download(src)
                raw = dl.data
                mime_hint = dl.mime_type
            except MediaSecurityError as exc:
                stats.warnings.append(f"media download blocked: {exc}")
            finally:
                stats.download_ms += (time.monotonic() - t0) * 1000.0

        # Step 3: inline data URI / base64 / inline SVG
        if raw is None and src.startswith("data:"):
            t0 = time.monotonic()
            try:
                processed = await self.processor.process_data_uri(src)
                stats.processing_ms += (time.monotonic() - t0) * 1000.0
                return await self._store_and_finalize(processed, stats=stats)
            except MediaSecurityError as exc:
                stats.processing_ms += (time.monotonic() - t0) * 1000.0
                stats.warnings.append(f"data URI rejected: {exc}")

        if raw is None and src.lstrip().startswith("<svg"):
            raw = src.encode("utf-8")
            mime_hint = "image/svg+xml"

        # Steps 5 & 6: localized or full question screenshot fallback
        if raw is None and self.screenshot_fallback and screenshot_fn is not None:
            t0 = time.monotonic()
            try:
                shot = await screenshot_fn(selector_hint)
                if shot is None and selector_hint is not None:
                    shot = await screenshot_fn(None)
                if shot:
                    raw = shot
                    mime_hint = "image/png"
            except Exception as exc:
                stats.warnings.append(f"screenshot fallback failed: {type(exc).__name__}")
            finally:
                stats.download_ms += (time.monotonic() - t0) * 1000.0

        if raw is None:
            return None, None

        t1 = time.monotonic()
        try:
            processed = await self.processor.process_bytes(raw, hint_mime=mime_hint)
        except MediaSecurityError as exc:
            stats.warnings.append(f"image validation failed: {exc}")
            return None, None
        finally:
            stats.processing_ms += (time.monotonic() - t1) * 1000.0

        return await self._store_and_finalize(
            processed,
            stats=stats,
            source_url=src if src.startswith(("http://", "https://")) else None,
        )

    async def _store_and_finalize(
        self,
        processed: object,
        *,
        stats: MultimodalStats,
        source_url: str | None = None,
    ) -> tuple[ContentBlock, str | None]:
        from ponki_worker.multimodal.processor import ProcessedImage

        if not isinstance(processed, ProcessedImage):
            raise TypeError(f"Expected ProcessedImage, got {type(processed).__name__}")
        asset = self.cache.put(
            processed.data,
            mime_type=processed.mime_type,
            width=processed.width,
            height=processed.height,
            source_url=source_url,
        )
        stats.image_count += 1
        stats.image_bytes += asset.size_bytes

        ocr_text: str | None = None
        if self.ocr_enabled and self.ocr_fn is not None and processed.mime_type != "image/svg+xml":
            try:
                text = await asyncio.to_thread(self.ocr_fn, processed.data)
                if text:
                    ocr_text = f"[OCR]: {text}"
            except Exception as exc:
                stats.warnings.append(f"optional OCR failed: {type(exc).__name__}")

        return self._to_block(asset), ocr_text

    @staticmethod
    def _to_block(asset: CachedAsset) -> ContentBlock:
        # Never expose original authenticated Moodle URLs to AI models: use opaque asset_id.
        return ContentBlock(
            type="image",
            value=asset.asset_id,
            mime_type=asset.mime_type,
            asset_id=asset.asset_id,
            sha256=asset.sha256,
            width=asset.width,
            height=asset.height,
            size_bytes=asset.size_bytes,
        )
