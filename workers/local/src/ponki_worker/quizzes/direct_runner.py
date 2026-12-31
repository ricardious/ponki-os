"""Direct Quiz Runner: Worker controls Moodle & queries AIProvider directly."""

import asyncio
import inspect
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ponki_contracts.quizzes import (
    ContextMode,
    ExecutionStatus,
    QuestionStatus,
    QuestionType,
    QuizJobPayload,
    QuizQuestionRecord,
    QuizQuestionResultIn,
    TimeoutPolicy,
    TimeoutScope,
    UnsupportedMultimodalPolicy,
)
from ponki_worker.integrations.moodle.brakes import HELD, reason_to_hold
from ponki_worker.integrations.moodle.errors import MoodleError
from ponki_worker.integrations.moodle.service import MoodleService
from ponki_worker.providers.base import (
    AIProvider,
    build_question_prompt,
    ordered_question_image_ids,
)
from ponki_worker.quizzes.timer import QuizTimer

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(slots=True)
class ModeRunOutcome:
    execution_status: ExecutionStatus
    moodle_attempt_id: str | None
    questions: list[QuizQuestionRecord] = field(default_factory=list)
    results: list[QuizQuestionResultIn] = field(default_factory=list)
    error_message: str | None = None
    agent_version: str | None = None
    left_open: bool = False  # not submitted: the owner has questions to answer


class DirectQuizRunner:
    """Executes a quiz in ``direct`` mode: structured extraction -> AIProvider -> Moodle submit."""

    def __init__(
        self,
        *,
        run_id: str,
        payload: QuizJobPayload,
        service: MoodleService,
        provider: AIProvider,
        timer: QuizTimer,
        cancel_event: asyncio.Event,
        on_question_done: Callable[[QuizQuestionRecord, QuizQuestionResultIn], Awaitable[None]]
        | None = None,
        on_progress: ProgressCallback | None = None,
        max_questions: int = 500,
        leave_held_open: bool = False,
        leave_open: bool = False,
        min_duration_ms: int | None = None,
    ) -> None:
        self.run_id = run_id
        self.payload = payload
        self.service = service
        self.provider = provider
        self.timer = timer
        self.cancel_event = cancel_event
        self.on_question_done = on_question_done
        self.on_progress = on_progress
        self.max_questions = max_questions
        self.leave_held_open = leave_held_open
        self.leave_open = leave_open
        self.min_duration_ms = min_duration_ms
        try:
            sig = inspect.signature(provider.solve)
            self._accepts_prompt_override = "prompt_override" in sig.parameters or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except (TypeError, ValueError):
            self._accepts_prompt_override = False

    def _collect_question_images(
        self, question: QuizQuestionRecord
    ) -> dict[str, tuple[bytes, str]]:
        images: dict[str, tuple[bytes, str]] = {}
        for asset_id in ordered_question_image_ids(question):
            loaded = self.service.get_image_asset(asset_id)
            if loaded is not None:
                images[asset_id] = (loaded[0], loaded[1].mime_type)
        return images

    async def run(self) -> ModeRunOutcome:
        started = await self.service.quiz_start()
        attempt_id = str(started.get("attempt_id") or "")
        questions: list[QuizQuestionRecord] = []
        results: list[QuizQuestionResultIn] = []
        aborted_error: str | None = None
        cancelled = False
        partial = False
        completed_quiz = False
        agent_version: str | None = None
        cumulative = self.payload.execution.context_mode is ContextMode.CUMULATIVE

        for step in range(self.max_questions):
            if self.cancel_event.is_set():
                cancelled = True
                break
            if self.timer.exam_deadline.expired():
                partial = True
                break

            q_start = time.monotonic()
            ext_start = time.monotonic()
            try:
                question = await self.service.read_question()
            except MoodleError as exc:
                err_ext_ms = (time.monotonic() - ext_start) * 1000.0
                synth_id = f"extract-error-{step + 1}"
                err_result = QuizQuestionResultIn(
                    question_id=synth_id,
                    question_key=synth_id,
                    question_index=step + 1,
                    question_type=QuestionType.UNSUPPORTED,
                    provider=self.provider.name,
                    model=self.provider.model,
                    extraction_ms=round(err_ext_ms, 3),
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.ERROR,
                    error_code=exc.code,
                    error_message=str(exc)[:500],
                )
                results.append(err_result)
                try:
                    await self.service.recover_session()
                    continue
                except Exception:
                    partial = True
                    break
            raw_ext_ms = (time.monotonic() - ext_start) * 1000.0
            if question is None:
                completed_quiz = True
                break

            questions.append(question)
            mm_stats = self.service.question_stats.get(question.question_id)
            download_ms = mm_stats.download_ms if mm_stats else 0.0
            processing_ms = mm_stats.processing_ms if mm_stats else 0.0
            extraction_ms = max(0.0, raw_ext_ms - download_ms - processing_ms)

            # Compute monotonic budget honoring exam deadline + Moodle timer + question timeout.
            try:
                q_deadline = self.timer.question_deadline(moodle_remaining_ms=question.remaining_ms)
            except TimeoutError:
                partial = True
                break

            result, ans_agent_version = await self._handle_one(
                question=question,
                q_start=q_start,
                q_deadline=q_deadline,
                extraction_ms=extraction_ms,
                download_ms=download_ms,
                processing_ms=processing_ms,
                image_count=mm_stats.image_count if mm_stats else 0,
                image_bytes=mm_stats.image_bytes if mm_stats else 0,
                cache_hits=mm_stats.cache_hits if mm_stats else 0,
                cache_misses=mm_stats.cache_misses if mm_stats else 0,
                cumulative=cumulative,
            )
            if ans_agent_version and not agent_version:
                agent_version = ans_agent_version
            results.append(result)
            if self.on_question_done is not None:
                await self.on_question_done(question, result)
            if self.on_progress is not None:
                await self.on_progress(
                    {
                        "current_question": step + 1,
                        "answered": sum(1 for r in results if r.status is QuestionStatus.ANSWERED),
                        "skipped": sum(1 for r in results if r.status is QuestionStatus.SKIPPED),
                        "timeouts": sum(1 for r in results if r.status is QuestionStatus.TIMEOUT),
                        "errors": sum(
                            1
                            for r in results
                            if r.status in (QuestionStatus.ERROR, QuestionStatus.INVALID)
                        ),
                        "remaining_ms": question.remaining_ms,
                        "phase": "running",
                    }
                )

            if result.status is QuestionStatus.TIMEOUT:
                policy = self.payload.execution.timeout_policy
                if policy is TimeoutPolicy.FAIL:
                    aborted_error = f"question {question.question_id} timed out"
                    break
                if policy is TimeoutPolicy.ABORT:
                    partial = True
                    break

            try:
                has_more = await self.service.advance_cursor()
            except MoodleError:
                try:
                    await self.service.recover_session()
                    has_more = await self.service.advance_cursor()
                except Exception:
                    partial = True
                    break
            if not has_more:
                completed_quiz = True
                break

        if not cancelled and not aborted_error and not completed_quiz:
            partial = True

        if not cancelled and not questions and not aborted_error:
            aborted_error = (
                "No se detectaron preguntas en el intento de Moodle (0 preguntas extraídas). "
                "Revisa el intento directamente en UEDi."
            )

        # Only submit if the full quiz was traversed cleanly without timeout, abort, or leave_open.
        left_open = (
            self.leave_open
            or partial
            or bool(aborted_error)
            or not completed_quiz
            or (self.leave_held_open and any(r.error_code == HELD for r in results))
        )
        if not cancelled and questions and not left_open:
            if self.min_duration_ms:
                rem_ms: int | None = None
                try:
                    rem_ms = await self.service.remaining_time()
                except Exception:
                    rem_ms = None
                if await self.timer.wait_for_min_duration(
                    self.min_duration_ms,
                    moodle_remaining_ms=rem_ms,
                    cancel_event=self.cancel_event,
                ):
                    cancelled = True
            if not cancelled:
                await self.service.finish_quiz()

        if cancelled:
            exec_status = ExecutionStatus.CANCELLED
        elif aborted_error:
            exec_status = ExecutionStatus.FAILED
        elif partial or left_open:
            exec_status = ExecutionStatus.PARTIALLY_COMPLETED
        else:
            exec_status = ExecutionStatus.COMPLETED

        return ModeRunOutcome(
            execution_status=exec_status,
            moodle_attempt_id=attempt_id or None,
            questions=questions,
            results=results,
            error_message=aborted_error,
            agent_version=agent_version,
            left_open=left_open,
        )

    async def _handle_one(
        self,
        *,
        question: QuizQuestionRecord,
        q_start: float,
        q_deadline: Any,
        extraction_ms: float,
        download_ms: float,
        processing_ms: float,
        image_count: int,
        image_bytes: int,
        cache_hits: int,
        cache_misses: int,
        cumulative: bool,
    ) -> tuple[QuizQuestionResultIn, str | None]:
        base_kwargs: dict[str, Any] = {
            "question_id": question.question_id,
            "question_key": question.question_key,
            "question_index": question.question_index,
            "question_type": question.question_type,
            "is_visual": question.has_images,
            "provider": self.provider.name,
            "model": self.provider.model,
            "extraction_ms": round(extraction_ms, 3),
            "download_ms": round(download_ms, 3),
            "processing_ms": round(processing_ms, 3),
            "image_count": image_count,
            "image_bytes": image_bytes,
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
        }

        if question.question_type is QuestionType.UNSUPPORTED:
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    prompt_build_ms=0.0,
                    serialization_ms=0.0,
                    inference_ms=0.0,
                    validation_ms=0.0,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.UNSUPPORTED,
                    error_code="E_UNSUPPORTED_QUESTION",
                    error_message="question type is not supported",
                ),
                None,
            )

        # Before any model sees it.
        if reason := reason_to_hold(question):
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    prompt_build_ms=0.0,
                    serialization_ms=0.0,
                    inference_ms=0.0,
                    validation_ms=0.0,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.SKIPPED,
                    error_code=HELD,
                    error_message=reason,
                ),
                None,
            )

        # Check multimodal compatibility and build the compact prompt once in memory.
        images: dict[str, tuple[bytes, str]] | None = None
        pb_t0 = time.monotonic()
        if question.has_images and self.payload.multimodal.enabled:
            if not self.provider.capabilities.images:
                pol = self.payload.multimodal.unsupported_policy
                if pol is UnsupportedMultimodalPolicy.SKIP:
                    pb_ms = round((time.monotonic() - pb_t0) * 1000.0, 3)
                    return (
                        QuizQuestionResultIn(
                            **base_kwargs,
                            prompt_build_ms=pb_ms,
                            serialization_ms=pb_ms,
                            inference_ms=0.0,
                            validation_ms=0.0,
                            submission_ms=0.0,
                            total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                            status=QuestionStatus.SKIPPED,
                            error_code="E_MULTIMODAL_UNSUPPORTED",
                            error_message=f"model {self.provider.model} does not support images",
                        ),
                        None,
                    )
                if pol is UnsupportedMultimodalPolicy.FAIL:
                    pb_ms = round((time.monotonic() - pb_t0) * 1000.0, 3)
                    return (
                        QuizQuestionResultIn(
                            **base_kwargs,
                            prompt_build_ms=pb_ms,
                            serialization_ms=pb_ms,
                            inference_ms=0.0,
                            validation_ms=0.0,
                            submission_ms=0.0,
                            total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                            status=QuestionStatus.ERROR,
                            error_code="E_MULTIMODAL_UNSUPPORTED",
                            error_message=f"model {self.provider.model} does not support images",
                        ),
                        None,
                    )
                images = None  # TEXT_ONLY explicitly requested
            else:
                images = self._collect_question_images(question)
        compact_prompt = build_question_prompt(question)
        prompt_build_ms = (time.monotonic() - pb_t0) * 1000.0
        pb_rounded = round(prompt_build_ms, 3)

        # Determine exact inference timeout respecting timeout_scope.
        if self.payload.execution.timeout_scope is TimeoutScope.QUESTION:
            budget_s = max(0.05, q_deadline.remaining_seconds())
        else:
            budget_s = max(
                0.05,
                min(
                    self.payload.execution.question_timeout_ms / 1000.0,
                    self.timer.exam_deadline.remaining_seconds(),
                ),
            )

        inf_t0 = time.monotonic()
        try:
            async with asyncio.timeout(budget_s):
                solve_kwargs: dict[str, Any] = {
                    "images": images,
                    "timeout_seconds": budget_s,
                    "cumulative": cumulative,
                }
                if self._accepts_prompt_override:
                    solve_kwargs["prompt_override"] = compact_prompt
                answer = await self.provider.solve(question, **solve_kwargs)
        except TimeoutError:
            inference_ms = (time.monotonic() - inf_t0) * 1000.0
            await self.provider.cancel()
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=0.0,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.TIMEOUT,
                    error_code="E_DEADLINE_EXCEEDED",
                    error_message="inference exceeded deadline",
                ),
                None,
            )
        except Exception as exc:
            inference_ms = (time.monotonic() - inf_t0) * 1000.0
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=0.0,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.ERROR,
                    error_code="E_PROVIDER_ERROR",
                    error_message=f"{type(exc).__name__}: {str(exc)[:300]}",
                ),
                None,
            )
        inference_ms = (time.monotonic() - inf_t0) * 1000.0

        # Validate deadline, JSON structure, and Moodle payload strictly before submission.
        val_t0 = time.monotonic()
        if q_deadline.expired() or self.timer.exam_deadline.expired():
            val_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    raw_response=answer.raw_response[:16_000],
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=val_ms,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.TIMEOUT,
                    error_code="E_LATE_ANSWER",
                    error_message="late answer rejected after deadline",
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                    image_tokens=answer.image_tokens,
                    estimated_cost_usd=answer.estimated_cost_usd,
                    cost_source=answer.cost_source,
                ),
                answer.agent_version,
            )

        if answer.parse_error:
            val_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    raw_response=answer.raw_response[:16_000],
                    selected=answer.selected,
                    answer_text=answer.text,
                    answer_fields=answer.fields,
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=val_ms,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.INVALID,
                    error_code="E_INVALID_ANSWER",
                    error_message=answer.parse_error,
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                    image_tokens=answer.image_tokens,
                    estimated_cost_usd=answer.estimated_cost_usd,
                    cost_source=answer.cost_source,
                ),
                answer.agent_version,
            )

        try:
            self.service.validate_answer_payload(
                question,
                selected=list(answer.selected or []),
                text=answer.text,
                fields=dict(answer.fields or {}),
            )
        except MoodleError as exc:
            val_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    raw_response=answer.raw_response[:16_000],
                    selected=answer.selected,
                    answer_text=answer.text,
                    answer_fields=answer.fields,
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=val_ms,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.INVALID,
                    error_code=exc.code,
                    error_message=str(exc)[:500],
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                    image_tokens=answer.image_tokens,
                    estimated_cost_usd=answer.estimated_cost_usd,
                    cost_source=answer.cost_source,
                ),
                answer.agent_version,
            )
        validation_ms = round((time.monotonic() - val_t0) * 1000.0, 3)

        await self.timer.apply_response_pacing(
            question_deadline=q_deadline, cancel_event=self.cancel_event
        )
        if q_deadline.expired() or self.timer.exam_deadline.expired():
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    raw_response=answer.raw_response[:16_000],
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=validation_ms,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.TIMEOUT,
                    error_code="E_LATE_ANSWER",
                    error_message="deadline expired before submission",
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                ),
                answer.agent_version,
            )

        sub_t0 = time.monotonic()
        try:
            submitted = await self.service.submit_answer(
                question_id=question.question_id,
                selected=answer.selected,
                text=answer.text,
                fields=answer.fields,
            )
            submission_ms = (time.monotonic() - sub_t0) * 1000.0
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    raw_response=answer.raw_response[:16_000],
                    selected=list(submitted.get("selected") or answer.selected),
                    selected_option_keys=list(submitted.get("selected_option_keys") or []),
                    answer_text=answer.text,
                    answer_fields=answer.fields,
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=validation_ms,
                    submission_ms=round(submission_ms, 3),
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.ANSWERED,
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                    image_tokens=answer.image_tokens,
                    estimated_cost_usd=answer.estimated_cost_usd,
                    cost_source=answer.cost_source,
                ),
                answer.agent_version,
            )
        except MoodleError as exc:
            submission_ms = (time.monotonic() - sub_t0) * 1000.0
            return (
                QuizQuestionResultIn(
                    **base_kwargs,
                    raw_response=answer.raw_response[:16_000],
                    selected=answer.selected,
                    answer_text=answer.text,
                    answer_fields=answer.fields,
                    prompt_build_ms=pb_rounded,
                    serialization_ms=pb_rounded,
                    inference_ms=round(inference_ms, 3),
                    validation_ms=validation_ms,
                    submission_ms=round(submission_ms, 3),
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.INVALID,
                    error_code=exc.code,
                    error_message=str(exc)[:500],
                    input_tokens=answer.input_tokens,
                    output_tokens=answer.output_tokens,
                    image_tokens=answer.image_tokens,
                    estimated_cost_usd=answer.estimated_cost_usd,
                    cost_source=answer.cost_source,
                ),
                answer.agent_version,
            )


def make_event_uid(run_id: str, label: str) -> str:
    return f"{run_id[:12]}-{label}-{uuid.uuid4().hex[:12]}"
