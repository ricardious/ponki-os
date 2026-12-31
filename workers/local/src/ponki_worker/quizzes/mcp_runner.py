"""MCP Quiz Runner: executes via scoped Unix-socket IPC + FastMCP tool surface."""

import asyncio
import base64
import inspect
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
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
)
from ponki_worker.integrations.moodle.brakes import HELD, reason_to_hold
from ponki_worker.integrations.moodle.errors import MoodleError
from ponki_worker.integrations.moodle.ipc import MoodleIpcClient, MoodleIpcServer
from ponki_worker.integrations.moodle.mcp_server import create_moodle_mcp_server
from ponki_worker.integrations.moodle.service import MoodleService
from ponki_worker.providers.base import (
    AIProvider,
    build_question_prompt,
    ordered_question_image_ids,
)
from ponki_worker.quizzes.direct_runner import ModeRunOutcome, ProgressCallback
from ponki_worker.quizzes.timer import QuizTimer


class MCPQuizRunner:
    """Runs quizzes through the authenticated Moodle MCP + IPC boundary.

    Starts a dedicated per-run Unix Domain Socket ``MoodleIpcServer`` and a scoped
    ``FastMCP`` server instance (zero global state), routes every read/answer/next/finish
    operation through the MCP IPC tools, tracks ``mcp_calls`` per question, and enforces
    all monotonic deadlines & strict answer validation.
    """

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

    async def run(self) -> ModeRunOutcome:
        with tempfile.TemporaryDirectory(prefix="ponki-mcp-ipc-") as tmp_dir:
            socket_path = Path(tmp_dir) / "moodle.sock"
            ipc_server = MoodleIpcServer(self.service, socket_path)
            await ipc_server.start()
            try:
                ipc_client = MoodleIpcClient(socket_path, ipc_server.token)
                # Instantiate scoped MCP server bound strictly to this IPC client.
                create_moodle_mcp_server(ipc_client)
                return await self._execute_via_ipc(ipc_client)
            finally:
                await ipc_server.close()

    async def _execute_via_ipc(self, ipc: MoodleIpcClient) -> ModeRunOutcome:
        started = await ipc.call("quiz_start")
        attempt_id = str((started or {}).get("attempt_id") or "")
        questions: list[QuizQuestionRecord] = []
        results: list[QuizQuestionResultIn] = []
        aborted_error: str | None = None
        cancelled = False
        partial = False
        completed_quiz = False
        cumulative = self.payload.execution.context_mode is ContextMode.CUMULATIVE

        for step in range(self.max_questions):
            if self.cancel_event.is_set():
                cancelled = True
                break
            if self.timer.exam_deadline.expired():
                partial = True
                break

            calls_before = self.service.mcp_calls
            q_start = time.monotonic()
            ext_t0 = time.monotonic()
            raw_q = await ipc.call("get_question")
            raw_ext_ms = (time.monotonic() - ext_t0) * 1000.0
            if not raw_q:
                completed_quiz = True
                break

            question = QuizQuestionRecord.model_validate(raw_q)
            questions.append(question)

            mm_stats = self.service.question_stats.get(question.question_id)
            download_ms = mm_stats.download_ms if mm_stats else 0.0
            processing_ms = mm_stats.processing_ms if mm_stats else 0.0
            extraction_ms = max(0.0, raw_ext_ms - download_ms - processing_ms)

            # Avoid an extra IPC round-trip when get_question already included remaining_ms.
            if question.remaining_ms is not None:
                remaining_ms = question.remaining_ms
            else:
                rem_resp = await ipc.call("get_remaining_time")
                remaining_ms = (rem_resp or {}).get("remaining_ms")

            try:
                q_deadline = self.timer.question_deadline(moodle_remaining_ms=remaining_ms)
            except TimeoutError:
                partial = True
                break

            # Fetch visual assets through MCP ``get_image`` concurrently when enabled.
            images: dict[str, tuple[bytes, str]] | None = None
            pb_t0 = time.monotonic()
            if (
                question.has_images
                and self.payload.multimodal.enabled
                and self.provider.capabilities.images
            ):
                asset_ids = ordered_question_image_ids(question)

                async def _fetch_img(aid: str) -> tuple[str, tuple[bytes, str] | None]:
                    try:
                        img_resp = await ipc.call("get_image", {"asset_id": aid})
                        return aid, (
                            base64.b64decode(img_resp["data_b64"]),
                            str(img_resp["mime_type"]),
                        )
                    except MoodleError:
                        return aid, None

                if len(asset_ids) == 1:
                    aid, entry = await _fetch_img(asset_ids[0])
                    images = {aid: entry} if entry is not None else {}
                elif asset_ids:
                    fetched = await asyncio.gather(*(_fetch_img(a) for a in asset_ids))
                    images = {aid: entry for aid, entry in fetched if entry is not None}
            compact_prompt = build_question_prompt(question)
            prompt_build_ms = round((time.monotonic() - pb_t0) * 1000.0, 3)

            unsupported = question.question_type is QuestionType.UNSUPPORTED
            held = "" if unsupported else reason_to_hold(question)
            if unsupported or held:
                skip_res = await ipc.call("skip_question")
                res = QuizQuestionResultIn(
                    question_id=question.question_id,
                    question_key=question.question_key,
                    question_index=question.question_index,
                    question_type=question.question_type,
                    is_visual=question.has_images,
                    provider=self.provider.name,
                    model=self.provider.model,
                    extraction_ms=round(extraction_ms, 3),
                    download_ms=round(download_ms, 3),
                    processing_ms=round(processing_ms, 3),
                    prompt_build_ms=prompt_build_ms,
                    serialization_ms=prompt_build_ms,
                    inference_ms=0.0,
                    validation_ms=0.0,
                    submission_ms=0.0,
                    total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                    status=QuestionStatus.SKIPPED if held else QuestionStatus.UNSUPPORTED,
                    error_code=HELD if held else "E_UNSUPPORTED_QUESTION",
                    error_message=held or None,
                    mcp_calls=self.service.mcp_calls - calls_before,
                    image_count=mm_stats.image_count if mm_stats else 0,
                    image_bytes=mm_stats.image_bytes if mm_stats else 0,
                    cache_hits=mm_stats.cache_hits if mm_stats else 0,
                    cache_misses=mm_stats.cache_misses if mm_stats else 0,
                )
                results.append(res)
                if self.on_question_done:
                    await self.on_question_done(question, res)
                if not (skip_res or {}).get("has_more"):
                    break
                continue

            budget_s = max(0.05, q_deadline.remaining_seconds())
            inf_t0 = time.monotonic()
            answer = None
            status = QuestionStatus.ANSWERED
            err_code: str | None = None
            err_msg: str | None = None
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
                await self.provider.cancel()
                status = QuestionStatus.TIMEOUT
                err_code = "E_DEADLINE_EXCEEDED"
                err_msg = "MCP inference exceeded deadline"
            except Exception as exc:
                status = QuestionStatus.ERROR
                err_code = "E_PROVIDER_ERROR"
                err_msg = f"{type(exc).__name__}: {str(exc)[:300]}"
            inference_ms = (time.monotonic() - inf_t0) * 1000.0

            submission_ms = 0.0
            validation_ms = 0.0
            selected: list[int] = []
            selected_keys: list[str] = []
            has_more = True

            val_t0 = time.monotonic()
            if answer is not None and (q_deadline.expired() or self.timer.exam_deadline.expired()):
                status = QuestionStatus.TIMEOUT
                err_code = "E_LATE_ANSWER"
                err_msg = "late answer rejected after deadline"
                validation_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
                skip_res = await ipc.call("skip_question")
                has_more = bool((skip_res or {}).get("has_more"))
            elif answer is not None and answer.parse_error:
                status = QuestionStatus.INVALID
                err_code = "E_INVALID_ANSWER"
                err_msg = answer.parse_error
                validation_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
                skip_res = await ipc.call("skip_question")
                has_more = bool((skip_res or {}).get("has_more"))
            elif answer is not None and status is QuestionStatus.ANSWERED:
                validation_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
                sub_t0 = time.monotonic()
                try:
                    # Single combined MCP call reduces round-trips (answer_and_next).
                    an = await ipc.call(
                        "answer_and_next",
                        {
                            "question_id": question.question_id,
                            "selected": answer.selected,
                            "text": answer.text,
                            "fields": answer.fields,
                        },
                    )
                    submission_ms = (time.monotonic() - sub_t0) * 1000.0
                    submitted = (an or {}).get("submitted") or {}
                    selected = list(submitted.get("selected") or answer.selected)
                    selected_keys = list(submitted.get("selected_option_keys") or [])
                    has_more = bool((an or {}).get("has_more"))
                except MoodleError as exc:
                    submission_ms = (time.monotonic() - sub_t0) * 1000.0
                    status = QuestionStatus.INVALID
                    err_code = exc.code
                    err_msg = str(exc)[:500]
                    skip_res = await ipc.call("skip_question")
                    has_more = bool((skip_res or {}).get("has_more"))
            else:
                validation_ms = round((time.monotonic() - val_t0) * 1000.0, 3)
                skip_res = await ipc.call("skip_question")
                has_more = bool((skip_res or {}).get("has_more"))

            res = QuizQuestionResultIn(
                question_id=question.question_id,
                question_key=question.question_key,
                question_index=question.question_index,
                question_type=question.question_type,
                is_visual=question.has_images,
                provider=self.provider.name,
                model=self.provider.model,
                raw_response=answer.raw_response[:16_000] if answer else None,
                selected=selected or (answer.selected if answer else []),
                selected_option_keys=selected_keys,
                answer_text=answer.text if answer else None,
                answer_fields=answer.fields if answer else {},
                extraction_ms=round(extraction_ms, 3),
                download_ms=round(download_ms, 3),
                processing_ms=round(processing_ms, 3),
                prompt_build_ms=prompt_build_ms,
                serialization_ms=prompt_build_ms,
                inference_ms=round(inference_ms, 3),
                validation_ms=validation_ms,
                submission_ms=round(submission_ms, 3),
                total_ms=round((time.monotonic() - q_start) * 1000.0, 3),
                status=status,
                error_code=err_code,
                error_message=err_msg,
                input_tokens=answer.input_tokens if answer else None,
                output_tokens=answer.output_tokens if answer else None,
                image_tokens=answer.image_tokens if answer else None,
                estimated_cost_usd=answer.estimated_cost_usd if answer else None,
                cost_source=answer.cost_source if answer else None,
                mcp_calls=self.service.mcp_calls - calls_before,
                image_count=mm_stats.image_count if mm_stats else 0,
                image_bytes=mm_stats.image_bytes if mm_stats else 0,
                cache_hits=mm_stats.cache_hits if mm_stats else 0,
                cache_misses=mm_stats.cache_misses if mm_stats else 0,
            )
            results.append(res)
            if self.on_question_done:
                await self.on_question_done(question, res)
            if self.on_progress:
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
                        "remaining_ms": remaining_ms,
                        "phase": "running",
                    }
                )

            if status is QuestionStatus.TIMEOUT:
                if self.payload.execution.timeout_policy is TimeoutPolicy.FAIL:
                    aborted_error = f"question {question.question_id} timed out"
                    break
                if self.payload.execution.timeout_policy is TimeoutPolicy.ABORT:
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
                    st = await ipc.call("quiz_status")
                    if isinstance(st, dict) and isinstance(st.get("remaining_ms"), int):
                        rem_ms = st["remaining_ms"]
                except Exception:
                    rem_ms = None
                if await self.timer.wait_for_min_duration(
                    self.min_duration_ms,
                    moodle_remaining_ms=rem_ms,
                    cancel_event=self.cancel_event,
                ):
                    cancelled = True
            if not cancelled:
                await ipc.call("quiz_finish")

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
            left_open=left_open,
        )
