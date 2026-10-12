
import hashlib
import json
from dataclasses import dataclass
from datetime import timezone

from pydantic import ValidationError

from online_school.domain import Submission
from online_school.errors import (
    IntakeError,
    InvalidSubmission,
    SubmissionConflict,
)
from online_school.repository import SubmissionRepository
from online_school.schemas import SubmissionInput


@dataclass(frozen=True, slots=True)
class IntakeResult:
    status: str
    submission: Submission


def _content_hash(payload: SubmissionInput) -> str:
    canonical = {
        "student_id": payload.student_id,
        "assignment_id": payload.assignment_id,
        "submitted_at": payload.submitted_at.astimezone(timezone.utc).isoformat(),
        "text": payload.text,
        "code": payload.code,
        "ai_declaration": payload.ai_declaration,
    }
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validation_errors(exc: ValidationError) -> list[IntakeError]:
    errors: list[IntakeError] = []
    for item in exc.errors(include_url=False):
        loc = item.get("loc", ())
        field = str(loc[0]) if loc else None
        error_type = str(item.get("type", ""))
        if error_type == "extra_forbidden":
            code = "UNKNOWN_FIELD"
            message = f"Неизвестное поле: {field}"
        elif field == "submitted_at":
            code = "INVALID_TIMESTAMP"
            message = str(item.get("msg", "Некорректный timestamp"))
        elif error_type in {"missing"}:
            code = "MISSING_FIELD"
            message = f"Обязательное поле отсутствует: {field}"
        elif field in {"submission_id", "student_id", "assignment_id"}:
            code = "INVALID_FIELD"
            message = str(item.get("msg", "Некорректное значение поля"))
        else:
            code = "SCHEMA_VIOLATION"
            message = str(item.get("msg", "Нарушение схемы"))
        errors.append(IntakeError(code=code, field=field, message=message))
    return errors


class SubmissionIntakeService:
    def __init__(self, repository: SubmissionRepository) -> None:
        self._repository = repository

    def accept_json(self, raw_json: str) -> IntakeResult:
        try:
            payload = SubmissionInput.model_validate_json(raw_json)
        except ValidationError as exc:
            errors = _validation_errors(exc)
            first = errors[0] if errors else IntakeError(
                code="SCHEMA_VIOLATION", field=None, message="Нарушение схемы"
            )
            raise InvalidSubmission(first) from exc
        except ValueError as exc:
            raise InvalidSubmission(
                IntakeError("INVALID_JSON", None, f"Некорректный JSON: {exc}")
            ) from exc

        return self.accept_input(payload)

    def accept_input(self, payload: SubmissionInput) -> IntakeResult:
        digest = _content_hash(payload)
        existing = self._repository.get(payload.submission_id)
        if existing is not None:
            if existing.content_hash == digest:
                return IntakeResult(status="duplicate", submission=existing)
            raise SubmissionConflict(
                IntakeError(
                    code="SUBMISSION_CONFLICT",
                    field="submission_id",
                    message="Этот submission_id уже используется для другой сдачи",
                )
            )

        submission = Submission(
            submission_id=payload.submission_id,
            student_id=payload.student_id,
            assignment_id=payload.assignment_id,
            submitted_at=payload.submitted_at,
            text=payload.text,
            code=payload.code,
            ai_declaration=payload.ai_declaration,
            content_hash=digest,
        )
        self._repository.add(submission)
        return IntakeResult(status="accepted", submission=submission)
