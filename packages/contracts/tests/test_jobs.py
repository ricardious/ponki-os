from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from ponki_contracts.jobs import (
    JOB_HANDLERS,
    Capability,
    JobClaimRequest,
    JobCompleteRequest,
    JobCreateRequest,
    JobFailRequest,
    JobType,
    JobView,
    validate_result,
)


def test_echo_create_normalises_payload_and_defaults():
    req = JobCreateRequest.model_validate({"type": "echo", "payload": {"message": " hi "}})
    assert req.type is JobType.ECHO
    assert req.payload == {"message": "hi"}
    assert (req.priority, req.max_attempts) == (50, 3)


@pytest.mark.parametrize(
    "payload",
    [{}, {"message": ""}, {"message": "x" * 4097}, {"message": "ok", "cmd": "rm -rf /"}],
)
def test_echo_payload_rejected(payload):
    with pytest.raises(ValidationError):
        JobCreateRequest.model_validate({"type": "echo", "payload": payload})


def test_unknown_job_type_and_extra_fields_rejected():
    with pytest.raises(ValidationError):
        JobCreateRequest.model_validate({"type": "shell", "payload": {"message": "x"}})
    with pytest.raises(ValidationError):
        JobCreateRequest.model_validate(
            {"type": "echo", "payload": {"message": "x"}, "user_id": str(uuid4())}
        )


def test_naive_datetimes_rejected_and_deadline_ordering():
    with pytest.raises(ValidationError):
        JobCreateRequest.model_validate(
            {"type": "echo", "payload": {"message": "x"}, "scheduled_at": "2026-01-01T00:00:00"}
        )
    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        JobCreateRequest(
            type=JobType.ECHO,
            payload={"message": "x"},
            scheduled_at=now,
            deadline_at=now - timedelta(seconds=1),
        )


@pytest.mark.parametrize("key", ["", "has space", "x" * 129, "ñ"])
def test_idempotency_key_format(key):
    with pytest.raises(ValidationError):
        JobCreateRequest.model_validate(
            {"type": "echo", "payload": {"message": "x"}, "idempotency_key": key}
        )


def test_priority_and_attempt_bounds():
    for field, value in [("priority", 101), ("priority", -1), ("max_attempts", 0)]:
        with pytest.raises(ValidationError):
            JobCreateRequest.model_validate(
                {"type": "echo", "payload": {"message": "x"}, field: value}
            )


def test_every_job_type_has_handler_with_capabilities():
    assert set(JOB_HANDLERS) == set(JobType)
    for spec in JOB_HANDLERS.values():
        assert spec.required_capabilities <= set(Capability)


def test_result_validation():
    assert validate_result(JobType.ECHO, {"message": "hi"}) == {"message": "hi"}
    with pytest.raises(ValidationError):
        validate_result(JobType.ECHO, {"message": "hi", "extra": 1})


def test_worker_requests_are_strict():
    token = uuid4()
    JobCompleteRequest(lease_token=token, result={"message": "x"})
    with pytest.raises(ValidationError):
        JobCompleteRequest.model_validate({"lease_token": "not-a-uuid", "result": {}})
    with pytest.raises(ValidationError):
        JobFailRequest.model_validate(
            {
                "lease_token": str(token),
                "error": {"code": "Bad Code", "message": "m", "retryable": True},
            }
        )
    with pytest.raises(ValidationError):
        JobClaimRequest.model_validate({"job_types": []})
    with pytest.raises(ValidationError):
        JobClaimRequest.model_validate({"worker_id": str(uuid4())})


def test_job_view_has_no_lease_token_and_tolerates_new_fields():
    assert "lease_token" not in JobView.model_fields
    now = datetime.now(UTC).isoformat()
    view = JobView.model_validate(
        {
            "id": str(uuid4()),
            "type": "echo",
            "status": "QUEUED",
            "priority": 50,
            "payload": {"message": "x"},
            "result": None,
            "error": None,
            "required_capabilities": ["echo"],
            "assigned_worker_id": None,
            "attempts": 0,
            "max_attempts": 3,
            "idempotency_key": None,
            "scheduled_at": now,
            "deadline_at": None,
            "lease_expires_at": None,
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "added_in_future_version": True,
        }
    )
    assert view.status == "QUEUED"
