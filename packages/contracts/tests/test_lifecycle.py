from datetime import timedelta

import pytest

from ponki_contracts.lifecycle import (
    TERMINAL_STATUSES,
    TRANSITIONS,
    TRIGGER_EVENT,
    InvalidTransitionError,
    JobStatus,
    JobTrigger,
    LeasePolicy,
    RetryPolicy,
    can_transition,
    next_status,
    resolve_failure,
)


def test_terminal_states_have_no_outgoing_transitions():
    for (src, _), _dst in TRANSITIONS.items():
        assert src not in TERMINAL_STATUSES


def test_every_trigger_is_reachable_and_audited():
    assert {t for (_, t) in TRANSITIONS} == set(JobTrigger)
    assert set(TRIGGER_EVENT) == set(JobTrigger)


@pytest.mark.parametrize(
    ("src", "trigger", "dst"),
    [
        (JobStatus.QUEUED, JobTrigger.CLAIM, JobStatus.RUNNING),
        (JobStatus.RUNNING, JobTrigger.COMPLETE, JobStatus.COMPLETED),
        (JobStatus.RUNNING, JobTrigger.FAIL_RETRY, JobStatus.QUEUED),
        (JobStatus.RUNNING, JobTrigger.LEASE_EXPIRED_RETRY, JobStatus.QUEUED),
        (JobStatus.RUNNING, JobTrigger.CANCEL, JobStatus.CANCELLED),
        (JobStatus.QUEUED, JobTrigger.DEADLINE_EXCEEDED, JobStatus.FAILED),
    ],
)
def test_allowed_transitions(src, trigger, dst):
    assert next_status(src, trigger) is dst


@pytest.mark.parametrize(
    ("src", "trigger"),
    [
        (JobStatus.QUEUED, JobTrigger.COMPLETE),
        (JobStatus.COMPLETED, JobTrigger.CANCEL),
        (JobStatus.CANCELLED, JobTrigger.COMPLETE),
        (JobStatus.FAILED, JobTrigger.CLAIM),
        (JobStatus.RUNNING, JobTrigger.CLAIM),
    ],
)
def test_forbidden_transitions(src, trigger):
    assert not can_transition(src, trigger)
    with pytest.raises(InvalidTransitionError):
        next_status(src, trigger)


def test_resolve_failure_matrix():
    rf = resolve_failure
    assert rf(attempts=1, max_attempts=3, retryable=True, deadline_passed=False) is (
        JobTrigger.FAIL_RETRY
    )
    assert rf(attempts=3, max_attempts=3, retryable=True, deadline_passed=False) is (
        JobTrigger.FAIL_FINAL
    )
    assert rf(attempts=1, max_attempts=3, retryable=False, deadline_passed=False) is (
        JobTrigger.FAIL_FINAL
    )
    assert rf(attempts=1, max_attempts=3, retryable=True, deadline_passed=True) is (
        JobTrigger.DEADLINE_EXCEEDED
    )
    assert (
        rf(attempts=1, max_attempts=3, retryable=True, deadline_passed=False, lease_expired=True)
        is JobTrigger.LEASE_EXPIRED_RETRY
    )
    # A non-retryable handler (irreversible side effects) is never retried after lease expiry.
    assert (
        rf(attempts=1, max_attempts=3, retryable=False, deadline_passed=False, lease_expired=True)
        is JobTrigger.LEASE_EXPIRED_FINAL
    )
    assert (
        rf(attempts=3, max_attempts=3, retryable=True, deadline_passed=False, lease_expired=True)
        is JobTrigger.LEASE_EXPIRED_FINAL
    )


def test_retry_backoff_is_exponential_and_capped():
    p = RetryPolicy()
    assert [p.delay_for(n).total_seconds() for n in (1, 2, 3)] == [30, 60, 120]
    assert p.delay_for(50) == timedelta(minutes=15)
    with pytest.raises(ValueError, match="attempts"):
        p.delay_for(0)


def test_lease_policy_validation():
    with pytest.raises(ValueError, match="heartbeat"):
        LeasePolicy(duration=timedelta(seconds=30), heartbeat_interval=timedelta(seconds=30))
