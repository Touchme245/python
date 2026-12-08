from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AssignmentRow(Base):
    __tablename__ = "assignments"

    assignment_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    teacher_id: Mapped[str] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(String(256))
    requirements: Mapped[list[str]] = mapped_column(JSON, default=list)
    allowed_templates: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SubmissionRow(Base):
    __tablename__ = "submissions"

    submission_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    student_id: Mapped[str] = mapped_column(String(128), index=True)
    assignment_id: Mapped[str] = mapped_column(
        ForeignKey("assignments.assignment_id"), index=True
    )
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    text: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    ai_declaration: Mapped[Any] = mapped_column(JSON)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class JobRow(Base):
    __tablename__ = "analysis_jobs"
    __table_args__ = (
        UniqueConstraint(
            "principal_id",
            "idempotency_key",
            name="uq_jobs_principal_idempotency",
        ),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    submission_id: Mapped[str] = mapped_column(
        ForeignKey("submissions.submission_id"), index=True
    )
    submission_hash: Mapped[str] = mapped_column(String(64))
    analyzer_id: Mapped[str] = mapped_column(String(128))
    analyzer_version: Mapped[str] = mapped_column(String(64), default="")
    config_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), index=True, default="queued")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    principal_id: Mapped[str] = mapped_column(String(128), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(256))
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)


class ReportRow(Base):
    __tablename__ = "analysis_reports"
    __table_args__ = (
        UniqueConstraint("job_id", "attempt_no", name="uq_reports_job_attempt"),
        Index(
            "uq_reports_canonical_job",
            "job_id",
            unique=True,
            sqlite_where=text("canonical = 1"),
            postgresql_where=text("canonical"),
        ),
    )

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_jobs.job_id"), index=True
    )
    submission_id: Mapped[str] = mapped_column(
        ForeignKey("submissions.submission_id"), index=True
    )
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    canonical: Mapped[bool] = mapped_column(Boolean, default=True)
    analyzer_id: Mapped[str] = mapped_column(String(128))
    analyzer_version: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class TeacherDecisionRow(Base):
    __tablename__ = "teacher_decisions"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('no_issue', 'needs_clarification', 'policy_violation')",
            name="ck_teacher_decisions_outcome",
        ),
    )

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    report_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_reports.report_id"), index=True
    )
    teacher_id: Mapped[str] = mapped_column(String(128), index=True)
    outcome: Mapped[str] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
