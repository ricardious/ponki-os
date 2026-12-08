"""Provider- and browser-agnostic multimodal benchmark protocol (Pydantic)."""

from typing import Literal

from pydantic import BaseModel, Field

from ponki_contracts.benchmarks import (
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultIn,
    ContentBlock,
    QuestionOption,
    QuestionStatus,
    QuestionType,
)


class Option(BaseModel):
    id: int
    option_key: str = ""
    content: list[ContentBlock] = Field(default_factory=list)


class Question(BaseModel):
    id: str
    question_key: str = ""
    type: Literal[
        "single_choice",
        "multiple_choice",
        "true_false",
        "text",
        "numeric",
        "select",
        "matching",
        "unsupported",
    ]
    content: list[ContentBlock]
    options: list[Option] = Field(default_factory=list)
    remaining_ms: int | None = None

    @classmethod
    def from_record(cls, rec: BenchmarkQuestionRecord) -> "Question":
        return cls(
            id=rec.question_id,
            question_key=rec.question_key,
            type=rec.question_type.value,
            content=list(rec.content),
            options=[
                Option(id=o.id, option_key=o.option_key, content=list(o.content))
                for o in rec.options
            ],
            remaining_ms=rec.remaining_ms,
        )


class Answer(BaseModel):
    question_id: str
    selected: list[int] = Field(default_factory=list)
    text: str | None = None
    fields: dict[str, str] = Field(default_factory=dict)


class QuestionResult(BaseModel):
    question_id: str
    provider: str
    model: str
    extraction_ms: float
    download_ms: float = 0.0
    processing_ms: float = 0.0
    serialization_ms: float = 0.0
    inference_ms: float
    submission_ms: float
    total_ms: float
    status: Literal["answered", "timeout", "invalid", "error", "skipped", "unsupported"]
    correct: bool | None = None
    score: float | None = None
    max_score: float | None = None

    @classmethod
    def from_contract(cls, item: BenchmarkQuestionResultIn) -> "QuestionResult":
        return cls(
            question_id=item.question_id,
            provider=item.provider,
            model=item.model,
            extraction_ms=item.extraction_ms,
            download_ms=item.download_ms,
            processing_ms=item.processing_ms,
            serialization_ms=item.serialization_ms,
            inference_ms=item.inference_ms,
            submission_ms=item.submission_ms,
            total_ms=item.total_ms,
            status=item.status.value,
            correct=item.correct,
            score=item.score,
            max_score=item.max_score,
        )


__all__ = [
    "Answer",
    "ContentBlock",
    "Option",
    "Question",
    "QuestionOption",
    "QuestionResult",
    "QuestionStatus",
    "QuestionType",
]
