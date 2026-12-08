from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from online_school.contracts import AnalysisReport, Assignment
from online_school.domain import Submission

from .models import (
    AssignmentRow,
    JobRow,
    ReportRow,
    SubmissionRow,
    TeacherDecisionRow,
)


def to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def to_domain_submission(row: SubmissionRow) -> Submission:
    return Submission(
        submission_id=row.submission_id,
        student_id=row.student_id,
        assignment_id=row.assignment_id,
        submitted_at=row.submitted_at,
        text=row.text,
        code=row.code,
        ai_declaration=row.ai_declaration,
        content_hash=row.content_hash,
    )


def to_domain_assignment(row: AssignmentRow) -> Assignment:
    return Assignment(
        assignment_id=row.assignment_id,
        title=row.title,
        requirements=tuple(row.requirements),
        allowed_templates=tuple(row.allowed_templates),
        teacher_id=row.teacher_id,
    )


def submission_to_dict(row: SubmissionRow) -> dict[str, Any]:
    return {
        "submission_id": row.submission_id,
        "student_id": row.student_id,
        "assignment_id": row.assignment_id,
        "submitted_at": to_iso(row.submitted_at),
        "content_hash": row.content_hash,
    }


def report_payload(report: AnalysisReport) -> dict[str, Any]:
    return {
        "rubric_feedback": list(report.rubric_feedback),
        "score": report.score,
        "similarity": report.similarity,
        "evidence": [asdict(item) for item in report.evidence],
        "metadata": report.metadata,
    }


def report_to_dict(row: ReportRow) -> dict[str, Any]:
    payload = dict(row.payload)
    return {
        "report_id": row.report_id,
        "job_id": row.job_id,
        "submission_id": row.submission_id,
        "attempt_no": row.attempt_no,
        "canonical": row.canonical,
        "analyzer_id": row.analyzer_id,
        "analyzer_version": row.analyzer_version,
        **payload,
        "created_at": to_iso(row.created_at),
    }


def decision_to_dict(row: TeacherDecisionRow) -> dict[str, Any]:
    return {
        "decision_id": row.decision_id,
        "report_id": row.report_id,
        "teacher_id": row.teacher_id,
        "outcome": row.outcome,
        "rationale": row.rationale,
        "created_at": to_iso(row.created_at),
    }


def job_to_dict(row: JobRow, report_id: str | None = None) -> dict[str, Any]:
    return {
        "job_id": row.job_id,
        "submission_id": row.submission_id,
        "submission_hash": row.submission_hash,
        "analyzer_id": row.analyzer_id,
        "analyzer_version": row.analyzer_version,
        "config_hash": row.config_hash,
        "status": row.status,
        "attempt_no": row.attempt_no,
        "created_at": to_iso(row.created_at),
        "started_at": to_iso(row.started_at),
        "finished_at": to_iso(row.finished_at),
        "duration_ms": row.duration_ms,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "report_id": report_id,
    }
