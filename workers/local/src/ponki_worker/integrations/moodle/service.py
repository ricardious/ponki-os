"""Single authoritative MoodleService shared by Quiz Runners and MCP Server (ADR-0027)."""

import asyncio
import logging
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ponki_contracts.quizzes import (
    ContentBlock,
    QuestionType,
    QuizQuestionRecord,
)
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.integrations.moodle.errors import (
    MoodleError,
    MoodleStateMismatchError,
)
from ponki_worker.integrations.moodle.jsonapi import JsonAPI
from ponki_worker.integrations.moodle.quiz import QuizController
from ponki_worker.integrations.moodle.session import MoodleLabTarget
from ponki_worker.integrations.moodle.transports.base import MoodleTransport
from ponki_worker.multimodal.cache import CachedAsset, MediaCache
from ponki_worker.multimodal.downloader import MediaSecurityError, SafeMediaDownloader
from ponki_worker.multimodal.extractor import MultimodalPipeline, MultimodalStats
from ponki_worker.multimodal.processor import MediaProcessor
from ponki_worker.notes.pdf import read_pdf

logger = logging.getLogger(__name__)
MAX_QUIZ_PDF_CHARS = 6_000


@dataclass(slots=True)
class RecordedAnswer:
    question_id: str
    selected: list[int] = field(default_factory=list)
    selected_option_keys: list[str] = field(default_factory=list)
    text: str | None = None
    fields: dict[str, str] = field(default_factory=dict)
    submission_ms: float = 0.0
    status: str = "answered"


class MoodleService:
    """Single source of truth for one authorized quiz execution.

    Enforces:
    - Target authorization & host allowlist.
    - Single multimodal enrichment pipeline (no duplicate downloading/caching).
    - Strict answer validation against active question ID, type, options & fields.
    - Complete separation between quiz execution and post-close deferred grading.
    - Zero credential leakage to MCP tools or AI models.
    """

    def __init__(
        self,
        target: MoodleLabTarget,
        transport: MoodleTransport,
        quiz_id: str,
        *,
        media_cache: MediaCache,
        initial_attempt_id: str | None = None,
        start_page: int | None = None,
        multimodal_enabled: bool = True,
        preserve_original: bool = True,
        download_concurrency: int = 4,
        screenshot_fallback: bool = True,
        ocr_enabled: bool = False,
        ocr_fn: Any = None,
        downloader_transport: Any = None,
    ) -> None:
        self.target = target
        self.transport = transport
        self.quiz_id = quiz_id
        self.media_cache = media_cache
        self.controller = QuizController(
            transport,
            quiz_id,
            initial_attempt_id=initial_attempt_id,
            start_page=start_page,
        )
        self._downloader: SafeMediaDownloader | None = None
        self._downloader_transport = downloader_transport
        self._multimodal_enabled = multimodal_enabled
        self._preserve_original = preserve_original
        self._download_concurrency = download_concurrency
        self._screenshot_fallback = screenshot_fallback
        self._ocr_enabled = ocr_enabled
        self._ocr_fn = ocr_fn
        self._pipeline: MultimodalPipeline | None = None
        self._json_api = JsonAPI(self)

        self.auth_ms: float = 0.0
        self.mcp_calls: int = 0
        self.enriched_questions: dict[str, QuizQuestionRecord] = {}
        self.question_stats: dict[str, MultimodalStats] = {}
        self.recorded_answers: dict[str, RecordedAnswer] = {}
        self._authenticated: bool = False

    async def initialize(self) -> dict[str, Any]:
        """Authenticate against the authorized Moodle target and prepare media downloader."""
        t0 = time.monotonic()
        auth = await self.transport.authenticate()
        self.auth_ms = (time.monotonic() - t0) * 1000.0
        self._authenticated = True
        cookies = await self.transport.session_cookies()
        merged_cookies = {**self.target.cookies, **cookies}
        self._downloader = SafeMediaDownloader(
            allowed_hosts=self.target.effective_allowed_hosts(),
            cookies=merged_cookies,
            concurrency=self._download_concurrency,
            transport=self._downloader_transport,
        )
        self._pipeline = MultimodalPipeline(
            self.media_cache,
            downloader=self._downloader,
            processor=MediaProcessor(preserve_original=self._preserve_original),
            enabled=self._multimodal_enabled,
            screenshot_fallback=self._screenshot_fallback,
            ocr_enabled=self._ocr_enabled,
            ocr_fn=self._ocr_fn,
        )
        return auth

    async def quiz_info(self) -> dict[str, Any]:
        info = await self.controller.info()
        return {
            "quiz_id": info.quiz_id,
            "title": info.title,
            "available": info.available,
            "can_start": info.can_start,
            "can_continue": info.can_continue,
            "attempts_left": info.attempts_left,
            "attempt_id": info.attempt_id,
            "time_limit_ms": info.time_limit_ms,
        }

    async def quiz_start(self) -> dict[str, Any]:
        attempt_id = await self.controller.start()
        return {
            "quiz_id": self.quiz_id,
            "attempt_id": attempt_id,
            "started": True,
        }

    async def quiz_status(self) -> dict[str, Any]:
        tr = self.controller.tracker
        return {
            "quiz_id": self.quiz_id,
            "attempt_id": tr.attempt_id,
            "started": tr.started,
            "finished": tr.finished,
            "current_page": tr.current_page,
            "seen_questions": len(tr.seen_question_ids),
            "answered_questions": len(tr.answered_question_ids),
            "skipped_questions": len(tr.skipped_question_ids),
            "remaining_ms": await self.controller.remaining_ms(),
            "reconnects": tr.reconnects,
        }

    async def read_question(self) -> QuizQuestionRecord | None:
        raw = await self.controller.current_question()
        if raw is None:
            return None
        if raw.question_id in self.enriched_questions:
            return self.enriched_questions[raw.question_id]
        enriched, stats = await self._enrich_question(raw)
        self.enriched_questions[enriched.question_id] = enriched
        self.question_stats[enriched.question_id] = stats
        return enriched

    async def _enrich_question(
        self, question: QuizQuestionRecord
    ) -> tuple[QuizQuestionRecord, MultimodalStats]:
        if self._pipeline is None:
            self._pipeline = MultimodalPipeline(
                self.media_cache,
                downloader=self._downloader,
                processor=MediaProcessor(preserve_original=self._preserve_original),
                enabled=self._multimodal_enabled,
                screenshot_fallback=self._screenshot_fallback,
                ocr_enabled=self._ocr_enabled,
                ocr_fn=self._ocr_fn,
            )
        stem_blocks, stem_stats = await self._pipeline.enrich_blocks(
            question.content, screenshot_fn=self.transport.screenshot
        )
        pdf_urls = [str(u) for u in (question.metadata.get("pdf_urls") or []) if u]
        if pdf_urls and self._downloader is not None:
            pdf_blocks = await self._extract_quiz_pdfs(pdf_urls)
            if pdf_blocks:
                stem_blocks = [*stem_blocks, *pdf_blocks]
        opts, opt_stats = await self._pipeline.enrich_options(
            question.options, screenshot_fn=self.transport.screenshot
        )
        combined = MultimodalStats(
            download_ms=stem_stats.download_ms + opt_stats.download_ms,
            processing_ms=stem_stats.processing_ms + opt_stats.processing_ms,
            image_count=stem_stats.image_count + opt_stats.image_count,
            image_bytes=stem_stats.image_bytes + opt_stats.image_bytes,
            cache_hits=stem_stats.cache_hits + opt_stats.cache_hits,
            cache_misses=stem_stats.cache_misses + opt_stats.cache_misses,
            warnings=[*stem_stats.warnings, *opt_stats.warnings],
        )
        has_images = any(b.type == "image" for b in stem_blocks) or any(
            b.type == "image" for o in opts for b in o.content
        )
        return (
            question.model_copy(
                update={"content": stem_blocks, "options": opts, "has_images": has_images}
            ),
            combined,
        )

    async def _extract_quiz_pdfs(self, pdf_urls: list[str]) -> list[ContentBlock]:
        """Download same-site PDF links embedded in a quiz question and extract text locally."""
        if self._downloader is None:
            return []
        blocks: list[ContentBlock] = []
        remaining = MAX_QUIZ_PDF_CHARS
        for idx, url in enumerate(pdf_urls[:3]):
            if remaining <= 200:
                break
            try:
                raw = await self._downloader.download_pdf(url)
            except (MediaSecurityError, PonkiError, OSError) as exc:
                logger.debug("Skipped quiz PDF download (%s): %s", idx, exc)
                continue
            fname = Path(urlparse(url).path).name or f"documento_{idx + 1}.pdf"

            def _extract(data: bytes) -> str:
                with tempfile.TemporaryDirectory(prefix="ponki-quiz-pdf-") as tmp_str:
                    dest = Path(tmp_str) / "doc.pdf"
                    dest.write_bytes(data)
                    return "\n".join(read_pdf(dest).pages).strip()

            try:
                text = await asyncio.to_thread(_extract, raw)
            except (ConfigurationError, OSError) as exc:
                logger.debug("Failed to extract quiz PDF text (%s): %s", fname, exc)
                continue
            if not text:
                continue
            snippet = text[:remaining]
            blocks.append(ContentBlock(type="text", value=f"[PDF adjunto: {fname}]\n{snippet}"))
            remaining -= len(snippet)
        return blocks

    def get_image_asset(self, asset_id: str) -> tuple[bytes, CachedAsset] | None:
        return self.media_cache.read_bytes(asset_id)

    async def remaining_time(self) -> int | None:
        return await self.controller.remaining_ms()

    def validate_answer_payload(
        self,
        question: QuizQuestionRecord,
        *,
        selected: list[int],
        text: str | None,
        fields: dict[str, str],
    ) -> list[str]:
        """Strict validation against question type, option ids, and required fields.

        Returns the list of matched stable ``option_key`` values. Raises ``MoodleError``
        if the answer is invalid (never silently guesses a fallback option).
        """
        qtype = question.question_type
        if qtype is QuestionType.UNSUPPORTED:
            raise MoodleError("E_UNSUPPORTED_QUESTION", "cannot answer unsupported question")

        if qtype in (QuestionType.SINGLE_CHOICE, QuestionType.TRUE_FALSE):
            if len(selected) != 1:
                raise MoodleError("E_NO_MATCH", f"{qtype.value} requires exactly 1 selected option")
            idx = selected[0]
            if not (0 <= idx < len(question.options)):
                raise MoodleError("E_NO_MATCH", f"option id {idx} out of range")
            return [question.options[idx].option_key]

        if qtype is QuestionType.MULTIPLE_CHOICE:
            if not selected:
                raise MoodleError("E_NOTHING_CHECKED", "multiple_choice requires at least 1 option")
            keys: list[str] = []
            seen: set[int] = set()
            for idx in selected:
                if idx in seen:
                    continue
                if not (0 <= idx < len(question.options)):
                    raise MoodleError("E_NO_MATCH", f"option id {idx} out of range")
                seen.add(idx)
                keys.append(question.options[idx].option_key)
            return keys

        if qtype is QuestionType.TEXT:
            if text is None or not text.strip():
                raise MoodleError("E_NO_INPUT", "text question requires non-empty text")
            return []

        if qtype is QuestionType.NUMERIC:
            if text is None or not text.strip():
                raise MoodleError("E_NO_INPUT", "numeric question requires a numeric value")
            try:
                float(text.strip().replace(",", "."))
            except ValueError as exc:
                raise MoodleError("E_NO_INPUT", f"invalid numeric answer: {text!r}") from exc
            return []

        if qtype in (QuestionType.SELECT, QuestionType.MATCHING):
            if not fields:
                raise MoodleError("E_NO_OPTION", f"{qtype.value} requires non-empty field mapping")
            return []

        raise MoodleError("E_UNSUPPORTED_QUESTION")

    async def submit_answer(
        self,
        *,
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        q = await self.read_question()
        if q is None:
            raise MoodleStateMismatchError("no active question to answer")
        if question_id and q.question_id != question_id:
            raise MoodleStateMismatchError(
                f"stale question_id {question_id!r}; active question is {q.question_id!r}"
            )
        sel = list(selected or [])
        fld = dict(fields or {})
        option_keys = self.validate_answer_payload(q, selected=sel, text=text, fields=fld)

        t0 = time.monotonic()
        outcome = await self.controller.submit_answer(q, selected=sel, text=text, fields=fld)
        sub_ms = (time.monotonic() - t0) * 1000.0

        self.recorded_answers[q.question_id] = RecordedAnswer(
            question_id=q.question_id,
            selected=sel,
            selected_option_keys=option_keys,
            text=text,
            fields=fld,
            submission_ms=sub_ms,
            status="answered",
        )
        return {
            "ok": True,
            "question_id": q.question_id,
            "selected": sel,
            "selected_option_keys": option_keys,
            "submission_ms": round(sub_ms, 3),
            "outcome": outcome,
        }

    async def advance_cursor(self) -> bool:
        """Advance to the next question/page without eagerly enriching it.

        Direct mode calls this at the end of a question so that the next iteration's
        ``read_question()`` measures extraction + media work cleanly under that question.
        """
        nxt = await self.controller.advance()
        return nxt is not None

    async def next_question(self) -> QuizQuestionRecord | None:
        nxt = await self.controller.advance()
        if nxt is None:
            return None
        return await self.read_question()

    async def answer_and_next(
        self,
        *,
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        submitted = await self.submit_answer(
            question_id=question_id, selected=selected, text=text, fields=fields
        )
        nxt = await self.next_question()
        return {
            "submitted": submitted,
            "next_question": nxt.model_dump(mode="json") if nxt else None,
            "has_more": nxt is not None,
            "remaining_ms": await self.remaining_time(),
        }

    async def skip_question(self) -> dict[str, Any]:
        cur = await self.read_question()
        skipped_id = cur.question_id if cur else None
        nxt = await self.controller.skip_current()
        if nxt is not None:
            nxt = await self.read_question()
        return {
            "skipped_question_id": skipped_id,
            "next_question": nxt.model_dump(mode="json") if nxt else None,
            "has_more": nxt is not None,
        }

    async def finish_quiz(self) -> dict[str, Any]:
        return await self.controller.finish()

    async def quiz_results(self) -> dict[str, Any]:
        """Returns permitted post-close grades, or ``available: False`` when deferred."""
        return await self.controller.results_after_finish()

    async def fetch_deferred_grades(self, attempt_id: str | None) -> dict[str, Any]:
        """Independent post-run grade sync without starting a new quiz attempt."""
        return await self.transport.fetch_review_grades(self.quiz_id, attempt_id)

    async def recover_session(self) -> dict[str, Any]:
        state = await self.controller.recover_session()
        return {"ok": True, "url": state.url, "page": state.page, "attempt_id": state.attempt_id}

    async def quiz_command(self, command: str | dict[str, Any]) -> dict[str, Any]:
        return await self._json_api.handle(command)

    async def close(self) -> None:
        if self._downloader is not None:
            await self._downloader.close()
            self._downloader = None
        await self.transport.close()
