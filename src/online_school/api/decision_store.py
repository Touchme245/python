from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .models import TeacherDecisionRow


class SqlDecisionStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create(
        self,
        report_id: str,
        teacher_id: str,
        outcome: str,
        rationale: str,
    ) -> TeacherDecisionRow:
        row = TeacherDecisionRow(
            decision_id=uuid4().hex,
            report_id=report_id,
            teacher_id=teacher_id,
            outcome=outcome,
            rationale=rationale,
        )
        with self._session_factory() as session:
            with session.begin():
                session.add(row)
        return row

    def list_for_report(self, report_id: str) -> list[TeacherDecisionRow]:
        with self._session_factory() as session:
            return list(
                session.scalars(
                    select(TeacherDecisionRow)
                    .where(TeacherDecisionRow.report_id == report_id)
                    .order_by(
                        TeacherDecisionRow.created_at,
                        TeacherDecisionRow.decision_id,
                    )
                ).all()
            )
