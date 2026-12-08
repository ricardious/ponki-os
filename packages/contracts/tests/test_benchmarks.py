"""Tests for Moodle AI Benchmark contracts and deferred evaluation scoring."""

import pytest
from pydantic import ValidationError

from ponki_contracts.benchmark_eval import (
    compute_metrics,
    derive_evaluation_status,
    grade_result_with_key,
)
from ponki_contracts.benchmarks import (
    AnswerKeyEntry,
    BenchmarkCreateRequest,
    BenchmarkExecutionConfig,
    BenchmarkJobPayload,
    BenchmarkQuestionResultIn,
    BenchmarkTargetCreateRequest,
    EvaluationStatus,
    QuestionStatus,
    QuestionType,
)
from ponki_contracts.moodle_url import (
    MoodleQuizPageKind,
    MoodleUrlError,
    extract_moodle_urls,
    match_registered_target,
    parse_moodle_quiz_url,
)


def _make_result(**overrides) -> BenchmarkQuestionResultIn:
    defaults = {
        "question_id": "att1:q1",
        "question_key": "qkey_12345678",
        "question_index": 0,
        "question_type": QuestionType.SINGLE_CHOICE,
        "is_visual": False,
        "provider": "openai",
        "model": "gpt-4o-mini",
        "selected": [1],
        "selected_option_keys": ["optkey_bbbbbbbb"],
        "extraction_ms": 12.0,
        "inference_ms": 120.0,
        "submission_ms": 15.0,
        "total_ms": 150.0,
        "status": QuestionStatus.ANSWERED,
    }
    defaults.update(overrides)
    return BenchmarkQuestionResultIn(**defaults)


def test_target_url_validation_rejects_non_local_http():
    BenchmarkTargetCreateRequest(
        slug="moodle-lab", label="Lab", base_url="https://lab.example.edu/"
    )
    BenchmarkTargetCreateRequest(slug="local-lab", label="Local", base_url="http://127.0.0.1:8080")
    with pytest.raises(ValidationError):
        BenchmarkTargetCreateRequest(slug="bad", label="Bad", base_url="http://moodle.external.edu")


def test_execution_config_rejects_reserve_gte_exam_timeout():
    with pytest.raises(ValidationError):
        BenchmarkExecutionConfig(exam_timeout_ms=1000, submission_reserve_ms=1000)


def test_benchmark_job_payload_defaults_and_validation():
    payload = BenchmarkJobPayload(target="moodle-lab", quiz_id="42", model="gpt-4o-mini")
    assert payload.execution.max_retries == 0
    assert payload.multimodal.ocr_enabled is False


def test_ungraded_questions_are_never_counted_as_incorrect():
    r1 = _make_result(question_id="q1", question_index=0, correct=None, score=None)
    r2 = _make_result(question_id="q2", question_index=1, is_visual=True, correct=None, score=None)

    assert derive_evaluation_status([r1, r2]) is EvaluationStatus.PENDING
    assert (
        derive_evaluation_status([r1, r2], current=EvaluationStatus.UNAVAILABLE)
        is EvaluationStatus.UNAVAILABLE
    )

    metrics = compute_metrics([r1, r2])
    assert metrics.total_questions == 2
    assert metrics.graded_questions == 0
    assert metrics.pending_grading_questions == 2
    assert metrics.correct == 0
    assert metrics.incorrect == 0
    assert metrics.accuracy is None
    assert metrics.total_score is None
    assert metrics.textual.accuracy is None
    assert metrics.visual.accuracy is None


def test_multiple_choice_partial_credit_and_option_key_randomization():
    # Option order shuffled: selected index is [2, 0] but option keys match [kA, kB]
    res = _make_result(
        question_type=QuestionType.MULTIPLE_CHOICE,
        selected=[2, 0],
        selected_option_keys=["optkey_a_1111", "optkey_b_2222"],
    )
    full_key = AnswerKeyEntry(
        question_key=res.question_key,
        correct_option_keys=["optkey_a_1111", "optkey_b_2222"],
        max_score=2.0,
    )
    correct, score, max_score, _ = grade_result_with_key(res, full_key)
    assert correct is True
    assert score == 2.0
    assert max_score == 2.0

    # Partial credit: 1 right out of 2 expected -> 0.5 * 2.0 = 1.0
    partial_res = _make_result(
        question_type=QuestionType.MULTIPLE_CHOICE,
        selected=[2],
        selected_option_keys=["optkey_a_1111"],
    )
    correct_p, score_p, _, _ = grade_result_with_key(partial_res, full_key)
    assert correct_p is False
    assert score_p == 1.0


def test_numeric_tolerance_and_matching_partial_credit():
    num_res = _make_result(
        question_type=QuestionType.NUMERIC,
        selected=[],
        selected_option_keys=[],
        answer_text="3,142",
    )
    num_key = AnswerKeyEntry(
        question_index=0, numeric_value=3.14, numeric_tolerance=0.01, max_score=1.0
    )
    c, s, _, _ = grade_result_with_key(num_res, num_key)
    assert c is True
    assert s == 1.0

    match_res = _make_result(
        question_type=QuestionType.MATCHING,
        selected=[],
        selected_option_keys=[],
        answer_fields={"HTTP": "80", "HTTPS": "22"},
    )
    match_key = AnswerKeyEntry(
        question_index=0,
        correct_fields={"HTTP": "80", "HTTPS": "443"},
        max_score=2.0,
        partial_credit=True,
    )
    mc, ms, _, _ = grade_result_with_key(match_res, match_key)
    assert mc is False
    assert ms == 1.0


def test_metrics_separate_textual_and_visual_and_percentiles():
    r1 = _make_result(
        question_id="q1",
        question_index=0,
        is_visual=False,
        total_ms=100.0,
        correct=True,
        score=1.0,
        max_score=1.0,
        input_tokens=50,
        output_tokens=10,
    )
    r2 = _make_result(
        question_id="q2",
        question_index=1,
        is_visual=True,
        total_ms=500.0,
        correct=False,
        score=0.5,
        max_score=1.0,
        image_count=2,
        image_bytes=4096,
        input_tokens=200,
        output_tokens=20,
    )
    r3 = _make_result(
        question_id="q3",
        question_index=2,
        is_visual=True,
        total_ms=300.0,
        correct=None,
        score=None,
    )
    assert derive_evaluation_status([r1, r2, r3]) is EvaluationStatus.PARTIALLY_GRADED
    m = compute_metrics([r1, r2, r3])
    assert m.graded_questions == 2
    assert m.pending_grading_questions == 1
    assert m.correct == 1
    assert m.partial == 1
    assert m.incorrect == 0
    assert m.accuracy == 0.5
    assert m.total_score == 1.5
    assert m.max_score == 2.0
    assert m.score_pct == 0.75
    assert m.p50_ms == 300.0
    assert m.textual.accuracy == 1.0
    assert m.visual.accuracy == 0.0
    assert m.visual.pending_grading == 1
    assert m.input_tokens == 250
    assert m.output_tokens == 30
    assert m.image_count == 2


def test_moodle_url_detection_parsing_ssrf_and_multi_instance_matching():
    sample_url = (
        "https://campus.example.edu/moodle-a/mod/quiz/attempt.php?attempt=91&cmid=42&page=2"
    )
    text = f"Corre esto {sample_url}. con openai gpt-4o"
    urls = extract_moodle_urls(text)
    assert urls == [sample_url]

    parsed = parse_moodle_quiz_url(urls[0])
    assert parsed.page_kind is MoodleQuizPageKind.ATTEMPT
    assert parsed.quiz_id == "42"
    assert parsed.attempt_id == "91"
    assert parsed.page == 2
    assert parsed.base_path == "/moodle-a"

    review = parse_moodle_quiz_url(
        "https://campus.example.edu/mod/quiz/review.php?attempt=91&cmid=42"
    )
    assert review.page_kind is MoodleQuizPageKind.REVIEW
    assert review.attempt_id == "91"

    # SSRF, embedded credentials, insecure non-local HTTP, and bad IDs rejected
    for bad in (
        "https://169.254.169.254/mod/quiz/view.php?id=1",
        "https://10.0.0.5/mod/quiz/view.php?id=1",
        "https://user:pass@campus.example.edu/mod/quiz/view.php?id=1",
        "http://campus.example.edu/mod/quiz/view.php?id=1",
        "https://campus.example.edu/mod/quiz/view.php?id=42;drop",
        "https://campus.example.edu/course/view.php?id=5",
    ):
        with pytest.raises(MoodleUrlError):
            parse_moodle_quiz_url(bad)

    # Localhost lab HTTP is allowed
    local = parse_moodle_quiz_url("http://127.0.0.1:8080/mod/quiz/view.php?id=7")
    assert local.quiz_id == "7"
    assert local.port == 8080

    # Multi-instance matching picks longest base path prefix
    class _Target:
        def __init__(self, slug: str, base_url: str, enabled: bool = True) -> None:
            self.slug = slug
            self.base_url = base_url
            self.allowed_hosts: list[str] = []
            self.enabled = enabled

    t_root = _Target("campus-root", "https://campus.example.edu")
    t_sub = _Target("campus-a", "https://campus.example.edu/moodle-a")
    t_other = _Target("other", "https://other.example.edu")
    matched, disabled = match_registered_target(parsed, [t_root, t_sub, t_other])
    assert matched is t_sub
    assert disabled is None

    # Unregistered domain returns (None, None)
    unreg = parse_moodle_quiz_url("https://unknown.example.edu/mod/quiz/view.php?id=5")
    assert match_registered_target(unreg, [t_root, t_sub]) == (None, None)

    # BenchmarkCreateRequest accepts moodle_url alone without manual target or quiz_id
    req = BenchmarkCreateRequest(moodle_url="https://campus.example.edu/mod/quiz/view.php?id=42")
    assert req.target is None
    assert req.quiz_id is None
    with pytest.raises(ValidationError):
        BenchmarkCreateRequest()
