
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Submission:
    submission_id: str
    student_id: str
    assignment_id: str
    submitted_at: datetime
    text: str
    code: str
    ai_declaration: bool | dict[str, object]
    content_hash: str
