from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from online_school.domain import Submission

from .models import SubmissionRow
from .serializers import to_domain_submission


class SqlSubmissionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, submission_id: str) -> Submission | None:
        row = self._session.get(SubmissionRow, submission_id)
        return to_domain_submission(row) if row is not None else None

    def add(self, submission: Submission) -> None:
        self._session.add(
            SubmissionRow(
                submission_id=submission.submission_id,
                student_id=submission.student_id,
                assignment_id=submission.assignment_id,
                submitted_at=submission.submitted_at,
                text=submission.text,
                code=submission.code,
                ai_declaration=submission.ai_declaration,
                content_hash=submission.content_hash,
            )
        )

    def count(self) -> int:
        value = self._session.scalar(select(func.count()).select_from(SubmissionRow))
        return int(value or 0)
