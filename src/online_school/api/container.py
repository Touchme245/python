from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from online_school.analysis_service import AnalyzerFactory
from online_school.config import AppConfig, build_application, load_assignments
from online_school.errors import InvalidSubmission, SubmissionConflict
from online_school.jobs.errors import JobConflictError, JobNotFoundError
from online_school.jobs.executor import (
    ExecutorSettings,
    JobContext,
    JobExecutor,
    JobState,
)
from online_school.schemas import SubmissionInput
from online_school.service import SubmissionIntakeService

from .decision_store import SqlDecisionStore
from .errors import ApiError
from .job_store import SqlJobStore
from .models import AssignmentRow, JobRow, ReportRow, SubmissionRow
from .repositories import SqlSubmissionRepository
from .schemas import SubmissionCreate
from .serializers import (
    decision_to_dict,
    job_to_dict,
    report_to_dict,
    submission_to_dict,
    to_domain_assignment,
    to_domain_submission,
)
from .settings import ApiSettings, Principal


class AppContainer:
    def __init__(
        self,
        settings: ApiSettings,
        engine: Any,
        session_factory: sessionmaker[Session],
        extra_factories: Mapping[str, AnalyzerFactory] | None = None,
        crash_hook: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.session_factory = session_factory
        self.logger = logging.getLogger("online_school.api")
        self.application = build_application(
            AppConfig(
                default_analyzer=settings.default_analyzer,
                allowed_analyzers=settings.allowed_analyzers,
            ),
            extra_factories=extra_factories,
        )
        self.registry = self.application.registry
        self.analysis_service = self.application.analysis_service
        self.job_store = SqlJobStore(session_factory)
        self.decision_store = SqlDecisionStore(session_factory)
        self.executor = JobExecutor(
            store=self.job_store,
            analysis_service=self.analysis_service,
            load_context=self.load_job_context,
            settings=ExecutorSettings(
                concurrency_limit=settings.concurrency_limit,
                queue_limit=settings.queue_limit,
                timeout_seconds=settings.job_timeout_seconds,
                max_attempts=settings.max_attempts,
                retry_base_seconds=settings.retry_base_seconds,
                retry_jitter_seconds=settings.retry_jitter_seconds,
            ),
            logger=self.logger,
            crash_hook=crash_hook,
        )

    def seed_assignments(self) -> None:
        assignments = load_assignments(self.settings.assignments_file)
        with self.session_factory() as session:
            with session.begin():
                for assignment in assignments:
                    row = session.get(AssignmentRow, assignment.assignment_id)
                    if row is None:
                        row = AssignmentRow(assignment_id=assignment.assignment_id)
                        session.add(row)
                    row.teacher_id = assignment.teacher_id
                    row.title = assignment.title
                    row.requirements = list(assignment.requirements)
                    row.allowed_templates = list(assignment.allowed_templates)

    def create_submission(
        self, principal: Principal, payload: SubmissionCreate
    ) -> tuple[dict[str, Any], int]:
        if principal.role != "student":
            raise ApiError(403, "STUDENT_ONLY", "Сдачу может отправить только студент")
        student_id = payload.student_id or principal.principal_id
        if student_id != principal.principal_id:
            raise ApiError(
                403,
                "STUDENT_MISMATCH",
                "Нельзя отправить сдачу от имени другого студента",
            )
        try:
            input_model = SubmissionInput(
                submission_id=payload.submission_id,
                student_id=student_id,
                assignment_id=payload.assignment_id,
                submitted_at=payload.submitted_at,
                text=payload.text,
                code=payload.code,
                ai_declaration=payload.ai_declaration,
            )
        except ValidationError as exc:
            raise ApiError(422, "SCHEMA_VIOLATION", self._validation_message(exc)) from exc
        with self.session_factory() as session:
            if session.get(AssignmentRow, payload.assignment_id) is None:
                raise ApiError(404, "ASSIGNMENT_NOT_FOUND", "Задание не найдено")
            service = SubmissionIntakeService(SqlSubmissionRepository(session))
            try:
                result = service.accept_input(input_model)
            except SubmissionConflict as exc:
                session.rollback()
                raise ApiError(409, exc.error.code, exc.error.message) from exc
            except InvalidSubmission as exc:
                session.rollback()
                raise ApiError(422, exc.error.code, exc.error.message) from exc
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ApiError(
                    409,
                    "SUBMISSION_CONFLICT",
                    "Конфликт идентификатора сдачи",
                ) from exc
            row = session.get(SubmissionRow, result.submission.submission_id)
            if row is None:
                raise ApiError(500, "SUBMISSION_NOT_SAVED", "Сдача не сохранилась")
            data = submission_to_dict(row)
            data["status"] = result.status
            return data, 201 if result.status == "accepted" else 200

    def get_submission(self, principal: Principal, submission_id: str) -> dict[str, Any]:
        with self.session_factory() as session:
            row = self._submission_or_404(session, principal, submission_id)
            return submission_to_dict(row)

    def request_analysis(
        self,
        principal: Principal,
        submission_id: str,
        analyzer_id: str,
        config: dict[str, Any],
        idempotency_key: str,
    ) -> tuple[dict[str, Any], bool]:
        try:
            analyzer = self.registry.create(analyzer_id)
        except ValueError as exc:
            raise ApiError(400, "UNKNOWN_ANALYZER", str(exc)) from exc
        try:
            config_hash = self._config_hash(
                analyzer_id, analyzer.analyzer_version, config
            )
        except (TypeError, ValueError) as exc:
            raise ApiError(422, "INVALID_CONFIG", "Конфигурация должна быть JSON-объектом") from exc
        with self.session_factory() as session:
            submission = self._submission_or_404(session, principal, submission_id)
            existing = session.scalar(
                select(JobRow).where(
                    JobRow.principal_id == principal.storage_id,
                    JobRow.idempotency_key == idempotency_key,
                )
            )
            if existing is not None:
                return self._idempotent_job(
                    session,
                    existing,
                    submission,
                    analyzer_id,
                    config_hash,
                ), False
            job = JobRow(
                job_id=self._new_id(),
                submission_id=submission.submission_id,
                submission_hash=submission.content_hash,
                analyzer_id=analyzer_id,
                analyzer_version=analyzer.analyzer_version,
                config_hash=config_hash,
                status="queued",
                attempt_no=1,
                principal_id=principal.storage_id,
                idempotency_key=idempotency_key,
                correlation_id=self._new_id(),
            )
            session.add(job)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                existing = session.scalar(
                    select(JobRow).where(
                        JobRow.principal_id == principal.storage_id,
                        JobRow.idempotency_key == idempotency_key,
                    )
                )
                if existing is None:
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT", "Конфликт ключа идемпотентности") from exc
                return self._idempotent_job(
                    session,
                    existing,
                    submission,
                    analyzer_id,
                    config_hash,
                ), False
            return job_to_dict(job, self._report_id(session, job.job_id)), True

    def get_job(self, principal: Principal, job_id: str) -> dict[str, Any]:
        with self.session_factory() as session:
            job = session.get(JobRow, job_id)
            if job is None:
                raise ApiError(404, "JOB_NOT_FOUND", "Задание не найдено")
            self._submission_or_404(session, principal, job.submission_id)
            return job_to_dict(job, self._report_id(session, job_id))

    def get_reports(
        self, principal: Principal, submission_id: str
    ) -> list[dict[str, Any]]:
        with self.session_factory() as session:
            self._submission_or_404(session, principal, submission_id)
            reports = session.scalars(
                select(ReportRow)
                .where(
                    ReportRow.submission_id == submission_id,
                    ReportRow.canonical.is_(True),
                )
                .order_by(ReportRow.created_at, ReportRow.report_id)
            ).all()
            return [report_to_dict(report) for report in reports]

    def create_teacher_decision(
        self,
        principal: Principal,
        report_id: str,
        outcome: str,
        rationale: str,
    ) -> dict[str, Any]:
        if principal.role != "teacher":
            raise ApiError(
                403,
                "TEACHER_ONLY",
                "Решение может сохранить только преподаватель",
            )
        rationale = rationale.strip()
        if outcome == "policy_violation" and not rationale:
            raise ApiError(
                422,
                "RATIONALE_REQUIRED",
                "Для policy_violation требуется непустое обоснование",
            )
        with self.session_factory() as session:
            self._report_or_404(session, principal, report_id)
        row = self.decision_store.create(
            report_id,
            principal.principal_id,
            outcome,
            rationale,
        )
        return decision_to_dict(row)

    def get_teacher_decisions(
        self, principal: Principal, report_id: str
    ) -> list[dict[str, Any]]:
        with self.session_factory() as session:
            self._report_or_404(session, principal, report_id)
        return [
            decision_to_dict(row)
            for row in self.decision_store.list_for_report(report_id)
        ]

    async def cancel_job(self, principal: Principal, job_id: str) -> dict[str, Any]:
        await asyncio.to_thread(self.get_job, principal, job_id)
        try:
            await self.executor.cancel(job_id)
        except JobNotFoundError as exc:
            raise ApiError(404, "JOB_NOT_FOUND", "Задание не найдено") from exc
        except JobConflictError as exc:
            raise ApiError(409, "JOB_ALREADY_FINISHED", str(exc)) from exc
        return await asyncio.to_thread(self.get_job, principal, job_id)

    def delete_job(self, job_id: str) -> None:
        self.job_store.delete_job(job_id)

    def load_job_context(self, job_id: str) -> JobContext | None:
        with self.session_factory() as session:
            job = session.get(JobRow, job_id)
            if job is None:
                return None
            submission = session.get(SubmissionRow, job.submission_id)
            if submission is None:
                return None
            assignment = session.get(AssignmentRow, submission.assignment_id)
            if assignment is None:
                return None
            return JobContext(
                state=JobState(
                    job_id=job.job_id,
                    submission_id=job.submission_id,
                    submission_hash=job.submission_hash,
                    analyzer_id=job.analyzer_id,
                    config_hash=job.config_hash,
                    status=job.status,
                    attempt_no=job.attempt_no,
                    error_code=job.error_code,
                    error_message=job.error_message,
                    correlation_id=job.correlation_id,
                    analyzer_version=job.analyzer_version,
                    created_at=job.created_at,
                    started_at=job.started_at,
                    finished_at=job.finished_at,
                ),
                submission=to_domain_submission(submission),
                assignment=to_domain_assignment(assignment),
            )

    def ready(self) -> bool:
        if not self.executor.started:
            return False
        try:
            with self.session_factory() as session:
                session.execute(text("SELECT 1"))
        except Exception:
            return False
        return True

    def diagnostics_summary(self, principal: Principal) -> dict[str, object]:
        if principal.role != "teacher":
            raise ApiError(403, "TEACHER_ONLY", "Сводка доступна только преподавателю")
        return self.job_store.summary()

    def close(self) -> None:
        self.engine.dispose()

    def _report_or_404(
        self, session: Session, principal: Principal, report_id: str
    ) -> ReportRow:
        report = session.get(ReportRow, report_id)
        if report is None:
            raise ApiError(404, "REPORT_NOT_FOUND", "Отчёт не найден")
        submission = session.get(SubmissionRow, report.submission_id)
        if submission is None or not self._can_access_submission(
            session, principal, submission
        ):
            raise ApiError(404, "REPORT_NOT_FOUND", "Отчёт не найден")
        return report

    def _submission_or_404(
        self, session: Session, principal: Principal, submission_id: str
    ) -> SubmissionRow:
        row = session.get(SubmissionRow, submission_id)
        if row is None or not self._can_access_submission(session, principal, row):
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "Сдача не найдена")
        return row

    def _can_access_submission(
        self, session: Session, principal: Principal, row: SubmissionRow
    ) -> bool:
        if principal.role == "student":
            return row.student_id == principal.principal_id
        assignment = session.get(AssignmentRow, row.assignment_id)
        return assignment is not None and assignment.teacher_id == principal.principal_id

    def _idempotent_job(
        self,
        session: Session,
        job: JobRow,
        submission: SubmissionRow,
        analyzer_id: str,
        config_hash: str,
    ) -> dict[str, Any]:
        if (
            job.submission_id != submission.submission_id
            or job.submission_hash != submission.content_hash
            or job.analyzer_id != analyzer_id
            or job.config_hash != config_hash
        ):
            raise ApiError(
                409,
                "IDEMPOTENCY_CONFLICT",
                "Ключ идемпотентности уже использован с другой нагрузкой",
            )
        return job_to_dict(job, self._report_id(session, job.job_id))

    @staticmethod
    def _report_id(session: Session, job_id: str) -> str | None:
        value = session.scalar(
            select(ReportRow.report_id).where(
                ReportRow.job_id == job_id,
                ReportRow.canonical.is_(True),
            )
        )
        return str(value) if value is not None else None

    @staticmethod
    def _config_hash(
        analyzer_id: str, analyzer_version: str, config: dict[str, Any]
    ) -> str:
        payload = json.dumps(
            {
                "analyzer_id": analyzer_id,
                "analyzer_version": analyzer_version,
                "config": config,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _validation_message(exc: ValidationError) -> str:
        parts = []
        for item in exc.errors(include_url=False):
            location = ".".join(str(value) for value in item.get("loc", ()))
            parts.append(f"{location}: {item.get('msg', 'validation error')}")
        return "; ".join(parts)

    @staticmethod
    def _new_id() -> str:
        return uuid.uuid4().hex
