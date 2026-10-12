from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IntakeError:
    code: str
    field: str | None
    message: str

    def to_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "field": self.field, "message": self.message}


class SubmissionIntakeException(Exception):

    def __init__(self, error: IntakeError) -> None:
        self.error = error
        super().__init__(error.message)


class SubmissionConflict(SubmissionIntakeException):
    """Raised when an existing ID is reused for different content."""


class InvalidSubmission(SubmissionIntakeException):
    """Raised when a submission violates a domain-level rule."""
