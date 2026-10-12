
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SubmissionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    submission_id: str = Field(min_length=1)
    student_id: str = Field(min_length=1)
    assignment_id: str = Field(min_length=1)
    submitted_at: datetime
    text: str
    code: str
    ai_declaration: bool | dict[str, object]

    @field_validator("submission_id", "student_id", "assignment_id")
    @classmethod
    def identifiers_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Поле не должно быть пустым или состоять из пробелов")
        return value

    @field_validator("submitted_at", mode="before")
    @classmethod
    def timestamp_must_include_timezone(cls, value: Any) -> Any:
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("Timestamp должен содержать временную зону")
            return parsed
        if isinstance(value, datetime):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Timestamp должен содержать временную зону")
            return value
        return value

    @field_validator("submitted_at")
    @classmethod
    def normalize_timestamp_to_utc(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)
