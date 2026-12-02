"""Job state machine, lease policy and retry policy.

Pure functions only: the PostgreSQL repository enforces the same rules with conditional
``UPDATE ... WHERE status = ...`` statements; these functions are the executable spec and
are what unit tests and services use to decide *which* transition to request.
"""

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    # Result reported, no active lease, waiting for an admin decision (ADR-0010).
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.COMPLETED, JobStatus.REJECTED, JobStatus.FAILED, JobStatus.CANCELLED}
)


class JobTrigger(StrEnum):
    """Every event that may move a job between states."""

    CLAIM = "claim"
    COMPLETE = "complete"
    SUBMIT_FOR_APPROVAL = "submit_for_approval"
    APPROVE = "approve"
    REJECT = "reject"
    FAIL_RETRY = "fail_retry"
    FAIL_FINAL = "fail_final"
    LEASE_EXPIRED_RETRY = "lease_expired_retry"
    LEASE_EXPIRED_FINAL = "lease_expired_final"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    CANCEL = "cancel"


TRANSITIONS: dict[tuple[JobStatus, JobTrigger], JobStatus] = {
    (JobStatus.QUEUED, JobTrigger.CLAIM): JobStatus.RUNNING,
    (JobStatus.QUEUED, JobTrigger.CANCEL): JobStatus.CANCELLED,
    (JobStatus.QUEUED, JobTrigger.DEADLINE_EXCEEDED): JobStatus.FAILED,
    (JobStatus.RUNNING, JobTrigger.COMPLETE): JobStatus.COMPLETED,
    (JobStatus.RUNNING, JobTrigger.SUBMIT_FOR_APPROVAL): JobStatus.WAITING_APPROVAL,
    (JobStatus.WAITING_APPROVAL, JobTrigger.APPROVE): JobStatus.COMPLETED,
    (JobStatus.WAITING_APPROVAL, JobTrigger.REJECT): JobStatus.REJECTED,
    (JobStatus.WAITING_APPROVAL, JobTrigger.CANCEL): JobStatus.CANCELLED,
    (JobStatus.RUNNING, JobTrigger.FAIL_RETRY): JobStatus.QUEUED,
    (JobStatus.RUNNING, JobTrigger.FAIL_FINAL): JobStatus.FAILED,
    (JobStatus.RUNNING, JobTrigger.LEASE_EXPIRED_RETRY): JobStatus.QUEUED,
    (JobStatus.RUNNING, JobTrigger.LEASE_EXPIRED_FINAL): JobStatus.FAILED,
    (JobStatus.RUNNING, JobTrigger.DEADLINE_EXCEEDED): JobStatus.FAILED,
    (JobStatus.RUNNING, JobTrigger.CANCEL): JobStatus.CANCELLED,
}


class InvalidTransitionError(ValueError):
    def __init__(self, current: JobStatus, trigger: JobTrigger) -> None:
        super().__init__(f"transition {trigger.value!r} not allowed from {current.value}")
        self.current = current
        self.trigger = trigger


def next_status(current: JobStatus, trigger: JobTrigger) -> JobStatus:
    """Return the target status or raise :class:`InvalidTransitionError`."""
    try:
        return TRANSITIONS[(current, trigger)]
    except KeyError:
        raise InvalidTransitionError(current, trigger) from None


def can_transition(current: JobStatus, trigger: JobTrigger) -> bool:
    return (current, trigger) in TRANSITIONS


class JobEventType(StrEnum):
    """Append-only audit events written in the same transaction as the state change."""

    CREATED = "created"
    CLAIMED = "claimed"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRY_SCHEDULED = "retry_scheduled"
    LEASE_EXPIRED = "lease_expired"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    CANCELLED = "cancelled"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVED = "approved"
    REJECTED = "rejected"


TRIGGER_EVENT: dict[JobTrigger, JobEventType] = {
    JobTrigger.CLAIM: JobEventType.CLAIMED,
    JobTrigger.COMPLETE: JobEventType.COMPLETED,
    JobTrigger.SUBMIT_FOR_APPROVAL: JobEventType.APPROVAL_REQUESTED,
    JobTrigger.APPROVE: JobEventType.APPROVED,
    JobTrigger.REJECT: JobEventType.REJECTED,
    JobTrigger.FAIL_RETRY: JobEventType.RETRY_SCHEDULED,
    JobTrigger.FAIL_FINAL: JobEventType.FAILED,
    JobTrigger.LEASE_EXPIRED_RETRY: JobEventType.LEASE_EXPIRED,
    JobTrigger.LEASE_EXPIRED_FINAL: JobEventType.LEASE_EXPIRED,
    JobTrigger.DEADLINE_EXCEEDED: JobEventType.DEADLINE_EXCEEDED,
    JobTrigger.CANCEL: JobEventType.CANCELLED,
}


# ---------------------------------------------------------------- leases


@dataclass(frozen=True, slots=True)
class LeasePolicy:
    """Server-side lease parameters. Times are computed with the database clock."""

    duration: timedelta = timedelta(seconds=120)
    heartbeat_interval: timedelta = timedelta(seconds=40)  # duration / 3

    def __post_init__(self) -> None:
        if self.duration <= timedelta(0):
            raise ValueError("lease duration must be positive")
        if not timedelta(0) < self.heartbeat_interval < self.duration:
            raise ValueError("heartbeat interval must be positive and shorter than the lease")


DEFAULT_LEASE_POLICY = LeasePolicy()


# ---------------------------------------------------------------- retries


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    base_delay: timedelta = timedelta(seconds=30)
    max_delay: timedelta = timedelta(minutes=15)

    def delay_for(self, attempts: int) -> timedelta:
        """Backoff before the next attempt, given attempts already consumed (>= 1)."""
        if attempts < 1:
            raise ValueError("attempts must be >= 1")
        exponent = min(attempts - 1, 20)  # avoid huge multipliers
        return min(self.base_delay * (2**exponent), self.max_delay)


DEFAULT_RETRY_POLICY = RetryPolicy()


def resolve_failure(
    *,
    attempts: int,
    max_attempts: int,
    retryable: bool,
    deadline_passed: bool,
    lease_expired: bool = False,
) -> JobTrigger:
    """Decide the trigger for a RUNNING job that failed or whose lease expired.

    ``attempts`` already includes the attempt that just ended (incremented on claim).

    ``retryable`` must already combine every veto: for a worker failure pass
    ``error.retryable and handler.retryable``; for a lease expiry pass ``handler.retryable``
    (the worker may have gone offline mid-way, so a handler with irreversible side effects
    is never auto-retried — ADR-0006).
    """
    if deadline_passed:
        return JobTrigger.DEADLINE_EXCEEDED
    can_retry = retryable and attempts < max_attempts
    if lease_expired:
        return JobTrigger.LEASE_EXPIRED_RETRY if can_retry else JobTrigger.LEASE_EXPIRED_FINAL
    return JobTrigger.FAIL_RETRY if can_retry else JobTrigger.FAIL_FINAL
