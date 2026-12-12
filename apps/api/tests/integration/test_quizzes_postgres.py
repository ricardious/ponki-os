"""Real PostgreSQL 18 integration tests for Moodle AI Quiz persistence (ADR-0027)."""

import asyncpg
import pytest

from ponki_api.repositories.errors import NotFoundError
from ponki_contracts.quiz_eval import compute_metrics
from ponki_contracts.quizzes import (
    ContentBlock,
    EvaluationStatus,
    ExecutionStatus,
    GradingSource,
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuestionOption,
    QuestionStatus,
    QuestionType,
    QuizEngine,
    QuizEventIn,
    QuizMode,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)

pytestmark = pytest.mark.postgres


async def test_postgres_quiz_lifecycle_owner_isolation_and_append_only_events(
    repos, conn, user_id, make_user
):
    other_user = await make_user()

    target = await repos.quizzes.upsert_target(
        user_id=user_id,
        slug="moodle-lab",
        label="Lab PG",
        base_url="https://lab.example.edu",
        allowed_hosts=["lab.example.edu"],
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
        enabled=True,
        notes="isolated lab",
        account_label="cuenta-1",
        is_default=True,
    )
    assert target.connection_status is MoodleConnectionStatus.DISCONNECTED
    assert target.is_default is True
    updated_t = await repos.quizzes.update_target_status(
        "moodle-lab",
        user_id=user_id,
        connection_status=MoodleConnectionStatus.CONNECTED,
        status_detail="verified in pg test",
        last_verified_at=None,
    )
    assert updated_t.connection_status is MoodleConnectionStatus.CONNECTED
    assert await repos.quizzes.get_target_by_slug("moodle-lab", user_id=other_user) is None

    run = await repos.quizzes.create_run(
        user_id=user_id,
        target_id=target.id,
        target_slug=target.slug,
        quiz_id="42",
        mode=QuizMode.MCP,
        engine=QuizEngine.PERSISTENT_BROWSER,
        provider="openai",
        model="gpt-4o-mini",
        config={"execution": {"question_timeout_ms": 15000}},
    )
    assert run.execution_status is ExecutionStatus.PENDING
    assert run.evaluation_status is EvaluationStatus.PENDING
    # Owner isolation
    assert await repos.quizzes.get_run(run.id, user_id=other_user) is None
    with pytest.raises(NotFoundError):
        await repos.quizzes.list_results(run.id, user_id=other_user)

    q1 = QuizQuestionRecord(
        question_id="att1:q1",
        question_key="qkey_pg_11111111",
        question_index=0,
        question_type=QuestionType.SINGLE_CHOICE,
        content=[ContentBlock(type="text", value="2 + 2 = ?")],
        options=[
            QuestionOption(
                id=0,
                option_key="opt_pg_111111",
                content=[ContentBlock(type="text", value="4")],
            )
        ],
        has_images=False,
    )
    r1 = QuizQuestionResultIn(
        question_id="att1:q1",
        question_key="qkey_pg_11111111",
        question_index=0,
        question_type=QuestionType.SINGLE_CHOICE,
        is_visual=False,
        provider="openai",
        model="gpt-4o-mini",
        raw_response='{"selected":[0]}',
        selected=[0],
        selected_option_keys=["opt_pg_111111"],
        extraction_ms=11.0,
        inference_ms=95.0,
        submission_ms=12.0,
        total_ms=120.0,
        status=QuestionStatus.ANSWERED,
        correct=None,
        score=None,
    )
    ev1 = QuizEventIn(
        event_uid="ev-pg-unique-0001",
        event_type="execution_finished",
        payload={"ok": True},
    )

    synced, qc, rc, ec = await repos.quizzes.worker_sync(
        run.id,
        user_id=user_id,
        attempt_number=1,
        moodle_attempt_id="att1",
        execution_status=ExecutionStatus.COMPLETED,
        evaluation_status=EvaluationStatus.UNAVAILABLE,
        progress={"answered": 1, "total_questions": 1},
        metrics=compute_metrics([r1]).model_dump(mode="json"),
        error_message=None,
        questions=[q1],
        results=[r1],
        events=[ev1],
        raw_score=None,
        max_score=None,
    )
    assert (qc, rc, ec) == (1, 1, 1)
    assert synced.execution_status is ExecutionStatus.COMPLETED
    assert synced.evaluation_status is EvaluationStatus.UNAVAILABLE

    # Duplicate event_uid is idempotent
    _, _, _, ec2 = await repos.quizzes.worker_sync(
        run.id,
        user_id=user_id,
        attempt_number=1,
        moodle_attempt_id="att1",
        execution_status=None,
        evaluation_status=None,
        progress=None,
        metrics=None,
        error_message=None,
        questions=[],
        results=[],
        events=[ev1],
        raw_score=None,
        max_score=None,
    )
    assert ec2 == 0

    # Append-only trigger rejects mutation on quiz_events even for schema owner
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("UPDATE quiz_events SET payload = '{}'::jsonb")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("DELETE FROM quiz_events")

    # Apply manual grade later and verify recalculation persisted
    r1_graded = r1.model_copy(update={"correct": True, "score": 1.0, "max_score": 1.0})
    graded_run = await repos.quizzes.apply_grades(
        run.id,
        user_id=user_id,
        updates=[
            {
                "question_id": "att1:q1",
                "correct": True,
                "score": 1.0,
                "max_score": 1.0,
                "correct_answer": {"option_keys": ["opt_pg_111111"]},
                "note": "verified manually",
            }
        ],
        source=GradingSource.MANUAL,
        evaluation_status=EvaluationStatus.GRADED,
        metrics=compute_metrics([r1_graded]).model_dump(mode="json"),
    )
    assert graded_run.evaluation_status is EvaluationStatus.GRADED
    assert graded_run.metrics["accuracy"] == 1.0
    stored_results = await repos.quizzes.list_results(run.id, user_id=user_id)
    assert stored_results[0].correct is True
    assert stored_results[0].grading_source is GradingSource.MANUAL

    # Per-user defaults persistence & attempt lookup
    assert await repos.quizzes.get_user_defaults(user_id=user_id) is None
    saved_def = await repos.quizzes.upsert_user_defaults(
        user_id=user_id,
        default_target="moodle-lab",
        mode=QuizMode.MCP,
        engine=QuizEngine.REST,
        provider="ollama",
        model="llama3.2-vision",
        config={"execution": {"question_timeout_ms": 20_000}},
    )
    assert saved_def.model == "llama3.2-vision"
    loaded_def = await repos.quizzes.get_user_defaults(user_id=user_id)
    assert loaded_def is not None
    assert loaded_def.mode is QuizMode.MCP
    assert await repos.quizzes.get_user_defaults(user_id=other_user) is None

    found_run = await repos.quizzes.find_run_by_moodle_attempt(
        user_id=user_id, target_id=target.id, moodle_attempt_id="att1"
    )
    assert found_run is not None
    assert found_run.id == run.id
