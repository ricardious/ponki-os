"""Domain errors raised by repositories. The API maps them to ``ponki_contracts.errors``."""

from uuid import UUID

from ponki_contracts.errors import ErrorCode, LeaseLostReason
from ponki_contracts.lifecycle import JobStatus, JobTrigger


class RepositoryError(Exception):
    code: ErrorCode = ErrorCode.INTERNAL_ERROR


class NotFoundError(RepositoryError):
    """Entity does not exist *or* belongs to another user (never leak which)."""

    code = ErrorCode.NOT_FOUND


class IdempotencyConflictError(RepositoryError):
    code = ErrorCode.IDEMPOTENCY_CONFLICT

    def __init__(self, existing_job_id: UUID) -> None:
        super().__init__("idempotency key reused with a different request")
        self.existing_job_id = existing_job_id


class InvalidJobTransitionError(RepositoryError):
    code = ErrorCode.INVALID_TRANSITION

    def __init__(self, job_id: UUID, current: JobStatus, trigger: JobTrigger) -> None:
        super().__init__(f"job {job_id}: {trigger.value} not allowed from {current.value}")
        self.job_id = job_id
        self.current = current
        self.trigger = trigger


class ApprovalMismatchError(RepositoryError):
    """The decision refers to a different version of the result than the stored one."""

    code = ErrorCode.CONFLICT


class LeaseLostError(RepositoryError):
    code = ErrorCode.LEASE_LOST

    def __init__(self, job_id: UUID, reason: LeaseLostReason) -> None:
        super().__init__(f"job {job_id}: lease lost ({reason.value})")
        self.job_id = job_id
        self.reason = reason


class DatabaseUnavailableError(RepositoryError):
    code = ErrorCode.SERVICE_UNAVAILABLE
