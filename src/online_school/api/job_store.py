from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from online_school.contracts import AnalysisReport
from online_school.jobs.executor import JobState

from .models import JobRow, ReportRow
from .serializers import report_payload


class SqlJobStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get_job(self, job_id: str) -> JobState | None:
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return None
            return JobState(
                job_id=row.job_id,
                submission_id=row.submission_id,
                submission_hash=row.submission_hash,
                analyzer_id=row.analyzer_id,
                config_hash=row.config_hash,
                status=row.status,
                attempt_no=row.attempt_no,
                error_code=row.error_code,
                error_message=row.error_message,
                correlation_id=row.correlation_id,
                analyzer_version=row.analyzer_version,
                created_at=row.created_at,
                started_at=row.started_at,
                finished_at=row.finished_at,
            )

    def mark_running(self, job_id: str, attempt_no: int, started_at: datetime) -> bool:
        with self._session_factory() as session:
            with session.begin():
                result = session.execute(
                    update(JobRow)
                    .where(
                        JobRow.job_id == job_id,
                        JobRow.status.in_(("queued", "retrying")),
                    )
                    .values(
                        status="running",
                        attempt_no=attempt_no,
                        started_at=started_at,
                        finished_at=None,
                        duration_ms=None,
                        error_code=None,
                        error_message=None,
                    )
                )
                return result.rowcount == 1

    def complete_success(
        self,
        job_id: str,
        attempt_no: int,
        report: AnalysisReport,
        duration_ms: int,
    ) -> str | None:
        report_id = uuid4().hex
        try:
            with self._session_factory() as session:
                with session.begin():
                    job = session.get(JobRow, job_id, with_for_update=True)
                    if job is None:
                        return None
                    existing = session.scalar(
                        select(ReportRow).where(
                            ReportRow.job_id == job_id,
                            ReportRow.canonical.is_(True),
                        )
                    )
                    if existing is not None:
                        if job.status in {
                            "queued",
                            "running",
                            "retrying",
                            "interrupted",
                        }:
                            job.status = "succeeded"
                            job.finished_at = datetime.now(timezone.utc)
                            job.error_code = None
                            job.error_message = None
                        return existing.report_id
                    if job.status != "running":
                        return None
                    session.add(
                        ReportRow(
                            report_id=report_id,
                            job_id=job_id,
                            submission_id=report.submission_id,
                            attempt_no=attempt_no,
                            canonical=True,
                            analyzer_id=report.analyzer_id,
                            analyzer_version=report.analyzer_version,
                            payload=report_payload(report),
                        )
                    )
                    job.status = "succeeded"
                    job.finished_at = datetime.now(timezone.utc)
                    job.duration_ms = duration_ms
                    job.error_code = None
                    job.error_message = None
                    session.flush()
        except IntegrityError:
            with self._session_factory() as session:
                existing = session.scalar(
                    select(ReportRow).where(
                        ReportRow.job_id == job_id,
                        ReportRow.canonical.is_(True),
                    )
                )
                return existing.report_id if existing is not None else None
        return report_id

    def record_retry(
        self,
        job_id: str,
        attempt_no: int,
        error_code: str,
        error_message: str,
        duration_ms: int,
    ) -> None:
        with self._session_factory() as session:
            with session.begin():
                job = session.get(JobRow, job_id, with_for_update=True)
                if job is None:
                    return
                if job.status not in {"queued", "running", "retrying"}:
                    return
                job.status = "retrying"
                job.attempt_no = attempt_no
                job.finished_at = None
                job.duration_ms = duration_ms
                job.error_code = error_code
                job.error_message = error_message

    def complete_failure(
        self,
        job_id: str,
        attempt_no: int,
        status: str,
        error_code: str,
        error_message: str,
        duration_ms: int,
    ) -> None:
        with self._session_factory() as session:
            with session.begin():
                job = session.get(JobRow, job_id, with_for_update=True)
                if job is None:
                    return
                if job.status not in {"queued", "running", "retrying", "interrupted"}:
                    return
                job.status = status
                job.attempt_no = attempt_no
                job.finished_at = datetime.now(timezone.utc)
                job.duration_ms = duration_ms
                job.error_code = error_code
                job.error_message = error_message

    def recover_incomplete(self) -> list[str]:
        queued: list[str] = []
        with self._session_factory() as session:
            with session.begin():
                jobs = session.scalars(
                    select(JobRow).where(
                        JobRow.status.in_(
                            ("queued", "running", "retrying", "interrupted")
                        )
                    )
                ).all()
                for job in jobs:
                    canonical = session.scalar(
                        select(ReportRow).where(
                            ReportRow.job_id == job.job_id,
                            ReportRow.canonical.is_(True),
                        )
                    )
                    if canonical is not None:
                        job.status = "succeeded"
                        job.finished_at = datetime.now(timezone.utc)
                        job.error_code = None
                        job.error_message = None
                    else:
                        job.status = "queued"
                        job.started_at = None
                        job.finished_at = None
                        job.error_code = "RECOVERED"
                        job.error_message = "Задание восстановлено после перезапуска"
                        queued.append(job.job_id)
        return queued

    def delete_job(self, job_id: str) -> None:
        with self._session_factory() as session:
            with session.begin():
                job = session.get(JobRow, job_id)
                if job is not None:
                    session.delete(job)

    def summary(self) -> dict[str, object]:
        with self._session_factory() as session:
            counts = {
                status: count
                for status, count in session.execute(
                    select(JobRow.status, func.count()).group_by(JobRow.status)
                )
            }
            durations = [
                row.duration_ms
                for row in session.scalars(
                    select(JobRow).where(JobRow.duration_ms.is_not(None))
                )
            ]
            retries = session.scalar(
                select(func.count()).select_from(JobRow).where(JobRow.attempt_no > 1)
            )
            retry_attempts = session.scalar(
                select(func.coalesce(func.sum(JobRow.attempt_no - 1), 0))
            )
            error_counts = {
                code: count
                for code, count in session.execute(
                    select(JobRow.error_code, func.count())
                    .where(JobRow.error_code.is_not(None))
                    .group_by(JobRow.error_code)
                )
            }
        ordered = sorted(durations)
        if not ordered:
            median = None
        elif len(ordered) % 2:
            median = ordered[len(ordered) // 2]
        else:
            middle = len(ordered) // 2
            median = (ordered[middle - 1] + ordered[middle]) / 2
        return {
            "jobs_by_status": counts,
            "completed_jobs": len(durations),
            "total_duration_ms": sum(durations),
            "average_duration_ms": (
                round(sum(durations) / len(durations), 2) if durations else None
            ),
            "median_duration_ms": median,
            "retries": retries or 0,
            "retry_attempts": int(retry_attempts or 0),
            "error_counts": error_counts,
        }
