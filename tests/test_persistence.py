from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from online_school.api.database import Base, make_engine, make_session_factory
from online_school.api.job_store import SqlJobStore
from online_school.api.models import AssignmentRow, JobRow, ReportRow, SubmissionRow
from online_school.contracts import AnalysisReport
from online_school.jobs.executor import JobState


def make_store(tmp_path: Path) -> tuple[SqlJobStore, object]:
    engine = make_engine(f"sqlite:///{tmp_path / 'store.db'}")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with factory() as session:
        with session.begin():
            session.add(
                AssignmentRow(
                    assignment_id="lab-01",
                    teacher_id="teacher-1",
                    title="Lab",
                    requirements=[],
                    allowed_templates=[],
                )
            )
            session.flush()
            session.add(
                SubmissionRow(
                    submission_id="submission-1",
                    student_id="alice",
                    assignment_id="lab-01",
                    submitted_at=datetime.now(timezone.utc),
                    text="text",
                    code="code",
                    ai_declaration=False,
                    content_hash="hash-1",
                )
            )
            session.flush()
            session.add(
                JobRow(
                    job_id="job-1",
                    submission_id="submission-1",
                    submission_hash="hash-1",
                    analyzer_id="length",
                    analyzer_version="1.0.0",
                    config_hash="config-1",
                    status="queued",
                    attempt_no=1,
                    principal_id="student:alice",
                    idempotency_key="key-1",
                    correlation_id="correlation-1",
                )
            )
    return SqlJobStore(factory), factory


def report() -> AnalysisReport:
    return AnalysisReport(
        "submission-1",
        "length",
        "1.0.0",
        rubric_feedback=("ok",),
        metadata={"safe": True},
    )


def test_success_and_report_are_written_in_one_transaction(tmp_path: Path) -> None:
    store, factory = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    report_id = store.complete_success("job-1", 1, report(), 12)
    assert report_id
    with factory() as session:
        job = session.get(JobRow, "job-1")
        assert job is not None
        assert job.status == "succeeded"
        assert job.duration_ms == 12
        reports = session.scalars(select(ReportRow)).all()
        assert len(reports) == 1
        assert reports[0].report_id == report_id
        assert reports[0].canonical is True


def test_success_is_idempotent_for_one_canonical_report(tmp_path: Path) -> None:
    store, factory = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    first = store.complete_success("job-1", 1, report(), 12)
    second = store.complete_success("job-1", 1, report(), 12)
    assert first == second
    with factory() as session:
        assert len(session.scalars(select(ReportRow)).all()) == 1


def test_late_report_after_timeout_is_not_written(tmp_path: Path) -> None:
    store, factory = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    store.complete_failure(
        "job-1",
        1,
        "timed_out",
        "JOB_TIMEOUT",
        "timeout",
        50,
    )
    assert store.complete_success("job-1", 1, report(), 60) is None
    with factory() as session:
        job = session.get(JobRow, "job-1")
        assert job is not None
        assert job.status == "timed_out"
        assert session.scalars(select(ReportRow)).all() == []


def test_report_write_error_rolls_back_job_status(tmp_path: Path) -> None:
    store, factory = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    bad_report = AnalysisReport(
        "submission-1",
        "length",
        "1.0.0",
        metadata={"not_json": object()},
    )
    with pytest.raises(Exception):
        store.complete_success("job-1", 1, bad_report, 12)
    with factory() as session:
        job = session.get(JobRow, "job-1")
        assert job is not None
        assert job.status == "running"
        assert session.scalars(select(ReportRow)).all() == []


def test_recovery_requeues_incomplete_and_finishes_saved_attempts(
    tmp_path: Path,
) -> None:
    store, factory = make_store(tmp_path)
    with factory() as session:
        with session.begin():
            session.add(
                JobRow(
                    job_id="job-saved",
                    submission_id="submission-1",
                    submission_hash="hash-1",
                    analyzer_id="length",
                    analyzer_version="1.0.0",
                    config_hash="config-2",
                    status="queued",
                    attempt_no=1,
                    principal_id="student:alice",
                    idempotency_key="key-2",
                    correlation_id="correlation-2",
                )
            )
    assert store.mark_running("job-saved", 1, datetime.now(timezone.utc))
    assert store.complete_success("job-saved", 1, report(), 5)
    queued = store.recover_incomplete()
    assert queued == ["job-1"]
    with factory() as session:
        saved = session.get(JobRow, "job-saved")
        pending = session.get(JobRow, "job-1")
        assert saved is not None and saved.status == "succeeded"
        assert pending is not None and pending.status == "queued"
        assert pending.error_code == "RECOVERED"


def test_retry_state_is_persisted_and_can_run_again(tmp_path: Path) -> None:
    store, factory = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    store.record_retry("job-1", 2, "ANALYZER_TRANSIENT", "temporary", 4)
    state = store.get_job("job-1")
    assert state is not None
    assert state.status == "retrying"
    assert state.attempt_no == 2
    assert state.error_code == "ANALYZER_TRANSIENT"
    assert store.mark_running("job-1", 2, datetime.now(timezone.utc))
    assert store.complete_success("job-1", 2, report(), 8)
    with factory() as session:
        job = session.get(JobRow, "job-1")
        assert job is not None
        assert job.status == "succeeded"
        assert job.attempt_no == 2


def test_recovery_requeues_retrying_job(tmp_path: Path) -> None:
    store, factory = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    store.record_retry("job-1", 2, "ANALYZER_TRANSIENT", "temporary", 4)
    queued = store.recover_incomplete()
    assert queued == ["job-1"]
    state = store.get_job("job-1")
    assert state is not None
    assert state.status == "queued"
    assert state.error_code == "RECOVERED"
    with factory() as session:
        job = session.get(JobRow, "job-1")
        assert job is not None
        assert job.started_at is None


def test_summary_reports_statuses_durations_and_retries(tmp_path: Path) -> None:
    store, _ = make_store(tmp_path)
    assert store.mark_running("job-1", 1, datetime.now(timezone.utc))
    store.record_retry("job-1", 2, "ANALYZER_TRANSIENT", "temporary", 4)
    assert store.mark_running("job-1", 2, datetime.now(timezone.utc))
    assert store.complete_success("job-1", 2, report(), 8)
    summary = store.summary()
    assert summary["jobs_by_status"] == {"succeeded": 1}
    assert summary["completed_jobs"] == 1
    assert summary["total_duration_ms"] == 8
    assert summary["retries"] == 1
    assert summary["retry_attempts"] == 1


def test_job_state_exposes_metadata(tmp_path: Path) -> None:
    store, _ = make_store(tmp_path)
    state = store.get_job("job-1")
    assert isinstance(state, JobState)
    assert state is not None
    assert state.correlation_id == "correlation-1"
    assert state.analyzer_version == "1.0.0"
    assert state.created_at is not None
