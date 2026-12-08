"""Structured JSON command protocol adapted from MoodleSolver ``jsonapi.py`` (MIT License).

Delegates all execution to ``MoodleService`` — zero duplicate business logic,
no CDN image server, no implicit OCR, and strict state/answer validation.
"""

import json
from typing import Any

from ponki_worker.integrations.moodle.errors import MoodleError, err
from ponki_worker.integrations.moodle.quiz import question_state_hash


class JsonAPI:
    """Handles structured ``quiz_command`` payloads for MCP and agent workflows."""

    def __init__(self, service: Any) -> None:
        self.service = service

    async def handle(self, command: str | dict[str, Any]) -> dict[str, Any]:
        try:
            payload = json.loads(command) if isinstance(command, str) else dict(command)
        except (ValueError, TypeError):
            return err("E_UNKNOWN_ACTION", detail="invalid JSON command")

        action = payload.get("action")
        try:
            if action == "state":
                q = await self.service.read_question()
                if q is None:
                    return {
                        "finished": True,
                        "question": None,
                        "status": await self.service.quiz_status(),
                    }
                return {
                    "question": q.model_dump(mode="json"),
                    "question_hash": question_state_hash(q),
                    "remaining_ms": await self.service.remaining_time(),
                }
            if action == "select":
                qid = str(payload.get("question_id") or "")
                selected = [int(i) for i in (payload.get("selected") or [])]
                return await self.service.submit_answer(question_id=qid, selected=selected)
            if action == "text":
                qid = str(payload.get("question_id") or "")
                value = str(payload.get("value") or "")
                return await self.service.submit_answer(question_id=qid, text=value)
            if action == "selects":
                qid = str(payload.get("question_id") or "")
                fields = {str(k): str(v) for k, v in (payload.get("fields") or {}).items()}
                return await self.service.submit_answer(question_id=qid, fields=fields)
            if action == "answer_and_next":
                qid = str(payload.get("question_id") or "")
                selected = [int(i) for i in (payload.get("selected") or [])]
                text = payload.get("text")
                fields = {str(k): str(v) for k, v in (payload.get("fields") or {}).items()}
                return await self.service.answer_and_next(
                    question_id=qid,
                    selected=selected,
                    text=str(text) if text is not None else None,
                    fields=fields,
                )
            if action == "skip":
                return await self.service.skip_question()
            if action == "confirm":
                nxt = await self.service.next_question()
                return {"next_question": nxt.model_dump(mode="json") if nxt else None}
            if action == "resume":
                return await self.service.recover_session()
            if action == "submit":
                return await self.service.finish_quiz()
            return err("E_UNKNOWN_ACTION", action=action)
        except MoodleError as exc:
            return err(exc.code, detail=str(exc))
