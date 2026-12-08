from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timezone

import pytest

from online_school.analysis_service import AnalysisService, AnalyzerRegistry
from online_school.contracts import AnalysisContext, AnalysisReport, Assignment
from online_school.domain import Submission
from online_school.jobs.errors import (
    AnalyzerPermanentError,
    AnalyzerTransientError,
    QueueFullError,
)
from online_school.jobs.executor import (
    ExecutorSettings,
    JobContext,
    JobExecutor,
    JobState,
)


class FakeStore:
    def __init__(self) -> None:
        self.jobs: dict[str, JobState] = {}
        self.reports: dict[str, AnalysisReport] = {}
        self.lock = threading.Lock()

    def add(self, job_id: str, status: str = "queued") -> None:
        self.jobs[job_id] = JobState(
            job_id,
            "submission",
            "hash",
            "test",
            "config",
            status,
            1,
        )

    def get_job(self, job_id: str) -> JobState | None:
        with self.lock:
            return self.jobs.get(job_id)

    def mark_running(self, job_id: str, attempt_no: int, started_at: datetime) -> bool:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status not in {"queued", "retrying"}:
                return False
            self.jobs[job_id] = JobState(
                job.job_id,
                job.submission_id,
                job.submission_hash,
                job.analyzer_id,
                job.config_hash,
                "running",
                attempt_no,
            )
            return True

    def complete_success(
        self,
        job_id: str,
        attempt_no: int,
        report: AnalysisReport,
        duration_ms: int,
    ) -> str | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "running":
                return None
            self.jobs[job_id] = JobState(
                job.job_id,
                job.submission_id,
                job.submission_hash,
                job.analyzer_id,
                job.config_hash,
                "succeeded",
                attempt_no,
            )
            self.reports[job_id] = report
            return f"report-{job_id}"

    def record_retry(
        self,
        job_id: str,
        attempt_no: int,
        error_code: str,
        error_message: str,
        duration_ms: int,
    ) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status not in {"queued", "running", "retrying"}:
                return
            self.jobs[job_id] = JobState(
                job.job_id,
                job.submission_id,
                job.submission_hash,
                job.analyzer_id,
                job.config_hash,
                "retrying",
                attempt_no,
                error_code,
            )

    def complete_failure(
        self,
        job_id: str,
        attempt_no: int,
        status: str,
        error_code: str,
        error_message: str,
        duration_ms: int,
    ) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status not in {
                "queued",
                "running",
                "retrying",
                "interrupted",
            }:
                return
            self.jobs[job_id] = JobState(
                job.job_id,
                job.submission_id,
                job.submission_hash,
                job.analyzer_id,
                job.config_hash,
                status,
                attempt_no,
                error_code,
            )

    def recover_incomplete(self) -> list[str]:
        with self.lock:
            queued = []
            for job_id, job in list(self.jobs.items()):
                if job.status in {"queued", "running", "retrying", "interrupted"}:
                    self.jobs[job_id] = JobState(
                        job.job_id,
                        job.submission_id,
                        job.submission_hash,
                        job.analyzer_id,
                        job.config_hash,
                        "queued",
                        job.attempt_no,
                    )
                    queued.append(job_id)
            return queued


class BlockingAnalyzer:
    analyzer_id = "test"
    analyzer_version = "1.0"
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()
    active = 0
    max_active = 0

    @classmethod
    def reset(cls) -> None:
        with cls.lock:
            cls.started.clear()
            cls.release.clear()
            cls.active = 0
            cls.max_active = 0

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        with type(self).lock:
            type(self).active += 1
            type(self).max_active = max(type(self).max_active, type(self).active)
            type(self).started.set()
        type(self).release.wait(5)
        with type(self).lock:
            type(self).active -= 1
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            rubric_feedback=("ok",),
        )


class FailingAnalyzer:
    analyzer_id = "test"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        raise RuntimeError("controlled failure")


class SlowAnalyzer:
    analyzer_id = "test"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        time.sleep(0.2)
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
        )


class TransientAnalyzer:
    analyzer_id = "test"
    analyzer_version = "1.0"
    failures = 0
    calls = 0

    @classmethod
    def reset(cls, failures: int) -> None:
        cls.failures = failures
        cls.calls = 0

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        type(self).calls += 1
        if type(self).failures > 0:
            type(self).failures -= 1
            raise AnalyzerTransientError("temporary")
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
        )


class PermanentAnalyzer:
    analyzer_id = "test"
    analyzer_version = "1.0"
    calls = 0

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        type(self).calls += 1
        raise AnalyzerPermanentError("permanent")


def make_submission(submission_id: str = "submission") -> Submission:
    return Submission(
        submission_id,
        "student",
        "assignment",
        datetime.now(timezone.utc),
        "text",
        "code",
        False,
        "hash",
    )


def make_executor(
    store: FakeStore,
    analyzer: type,
    concurrency: int = 3,
    queue_limit: int = 5,
    timeout: float = 1.0,
    max_attempts: int = 3,
    crash_hook=None,
    retry_base_seconds: float = 0,
    retry_jitter_seconds: float = 0,
    sleep=None,
    random_source=None,
) -> JobExecutor:
    registry = AnalyzerRegistry({"test": analyzer})
    service = AnalysisService(registry)

    def load_context(job_id: str) -> JobContext | None:
        state = store.get_job(job_id)
        if state is None:
            return None
        return JobContext(state, make_submission(), Assignment("assignment", "A"))

    return JobExecutor(
        store,
        service,
        load_context,
        ExecutorSettings(
            concurrency,
            queue_limit,
            timeout,
            max_attempts=max_attempts,
            retry_base_seconds=retry_base_seconds,
            retry_jitter_seconds=retry_jitter_seconds,
        ),
        crash_hook=crash_hook,
        sleep=sleep,
        random_source=random_source,
    )


def test_concurrency_limit_and_queue_overflow() -> None:
    async def scenario() -> None:
        BlockingAnalyzer.reset()
        store = FakeStore()
        executor = make_executor(store, BlockingAnalyzer, concurrency=3, queue_limit=5)
        executor.start()
        accepted = []
        rejected = 0
        for index in range(20):
            job_id = f"job-{index}"
            store.add(job_id)
            try:
                executor.enqueue(job_id)
                accepted.append(job_id)
            except QueueFullError:
                rejected += 1
            await asyncio.sleep(0)
        for _ in range(200):
            if BlockingAnalyzer.active >= 3:
                break
            await asyncio.sleep(0.01)
        assert BlockingAnalyzer.max_active <= 3
        assert rejected > 0
        BlockingAnalyzer.release.set()
        await executor.wait_idle(timeout=10)
        await executor.stop()
        assert len(accepted) < 20
        assert all(store.jobs[job_id].status == "succeeded" for job_id in accepted)
        assert BlockingAnalyzer.max_active == 3

    asyncio.run(scenario())


def test_timeout_marks_job_timed_out() -> None:
    async def scenario() -> None:
        store = FakeStore()
        store.add("job")
        executor = make_executor(store, SlowAnalyzer, timeout=0.05)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["job"].status == "timed_out"
        assert store.jobs["job"].error_code == "JOB_TIMEOUT"
        assert "job" not in store.reports

    asyncio.run(scenario())


def test_cancel_running_job() -> None:
    async def scenario() -> None:
        BlockingAnalyzer.reset()
        store = FakeStore()
        store.add("job")
        executor = make_executor(store, BlockingAnalyzer, concurrency=1, queue_limit=2)
        executor.start()
        executor.enqueue("job")
        await asyncio.to_thread(BlockingAnalyzer.started.wait, 2)
        await executor.cancel("job")
        BlockingAnalyzer.release.set()
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["job"].status == "cancelled"
        assert "job" not in store.reports

    asyncio.run(scenario())


def test_cancel_queued_job() -> None:
    async def scenario() -> None:
        BlockingAnalyzer.reset()
        store = FakeStore()
        store.add("first")
        store.add("second")
        executor = make_executor(store, BlockingAnalyzer, concurrency=1, queue_limit=2)
        executor.start()
        executor.enqueue("first")
        await asyncio.to_thread(BlockingAnalyzer.started.wait, 2)
        executor.enqueue("second")
        await executor.cancel("second")
        BlockingAnalyzer.release.set()
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["first"].status == "succeeded"
        assert store.jobs["second"].status == "cancelled"

    asyncio.run(scenario())


def test_analyzer_error_marks_failed() -> None:
    async def scenario() -> None:
        store = FakeStore()
        store.add("job")
        executor = make_executor(store, FailingAnalyzer)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["job"].status == "failed"
        assert store.jobs["job"].error_code == "ANALYZER_ERROR"

    asyncio.run(scenario())


def test_recover_incomplete_job() -> None:
    async def scenario() -> None:
        store = FakeStore()
        store.add("job", status="running")
        executor = make_executor(store, FailingAnalyzer)
        executor.start()
        recovered = await executor.recover()
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert recovered == 1
        assert store.jobs["job"].status == "failed"

    asyncio.run(scenario())


def test_recover_enqueues_more_jobs_than_queue_limit() -> None:
    async def scenario() -> None:
        TransientAnalyzer.reset(0)
        store = FakeStore()
        for index in range(12):
            store.add(f"job-{index}", status="running")
        executor = make_executor(
            store, TransientAnalyzer, concurrency=2, queue_limit=2
        )
        executor.start()
        recovered = await executor.recover()
        await executor.wait_idle(timeout=10)
        await executor.stop()
        assert recovered == 12
        assert all(job.status == "succeeded" for job in store.jobs.values())

    asyncio.run(scenario())


def test_retry_uses_exponential_backoff_and_bounded_jitter() -> None:
    class FixedRandom:
        def uniform(self, lower: float, upper: float) -> float:
            return (lower + upper) / 2

    async def scenario() -> None:
        delays: list[float] = []

        async def fake_sleep(delay: float) -> None:
            delays.append(delay)

        TransientAnalyzer.reset(2)
        store = FakeStore()
        store.add("job")
        executor = make_executor(
            store,
            TransientAnalyzer,
            max_attempts=3,
            retry_base_seconds=0.1,
            retry_jitter_seconds=0.04,
            sleep=fake_sleep,
            random_source=FixedRandom(),
        )
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["job"].status == "succeeded"
        assert delays == pytest.approx([0.12, 0.22])

    asyncio.run(scenario())


def test_executor_stop_leaves_no_workers() -> None:
    async def scenario() -> None:
        store = FakeStore()
        executor = make_executor(store, FailingAnalyzer)
        executor.start()
        await executor.stop()
        assert executor.started is False

    asyncio.run(scenario())


def test_transient_error_is_retried_and_succeeds() -> None:
    async def scenario() -> None:
        TransientAnalyzer.reset(2)
        store = FakeStore()
        store.add("job")
        executor = make_executor(store, TransientAnalyzer, max_attempts=3)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert TransientAnalyzer.calls == 3
        assert store.jobs["job"].status == "succeeded"
        assert store.jobs["job"].attempt_no == 3
        assert "job" in store.reports

    asyncio.run(scenario())


def test_permanent_error_is_not_retried() -> None:
    async def scenario() -> None:
        PermanentAnalyzer.calls = 0
        store = FakeStore()
        store.add("job")
        executor = make_executor(store, PermanentAnalyzer, max_attempts=5)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert PermanentAnalyzer.calls == 1
        assert store.jobs["job"].status == "failed"
        assert store.jobs["job"].error_code == "ANALYZER_PERMANENT"

    asyncio.run(scenario())


def test_retry_exhaustion_is_terminal() -> None:
    async def scenario() -> None:
        TransientAnalyzer.reset(10)
        store = FakeStore()
        store.add("job")
        executor = make_executor(store, TransientAnalyzer, max_attempts=3)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert TransientAnalyzer.calls == 3
        assert store.jobs["job"].status == "failed"
        assert store.jobs["job"].error_code == "ANALYZER_TRANSIENT"
        assert "job" not in store.reports

    asyncio.run(scenario())


def test_cancel_during_retry_delay_marks_cancelled() -> None:
    async def scenario() -> None:
        delay_started = asyncio.Event()
        release = asyncio.Event()

        async def fake_sleep(delay: float) -> None:
            delay_started.set()
            await release.wait()

        TransientAnalyzer.reset(10)
        store = FakeStore()
        store.add("job")
        executor = make_executor(
            store,
            TransientAnalyzer,
            max_attempts=5,
            retry_base_seconds=1,
            sleep=fake_sleep,
        )
        executor.start()
        executor.enqueue("job")
        await asyncio.wait_for(delay_started.wait(), timeout=5)
        await executor.cancel("job")
        release.set()
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert TransientAnalyzer.calls == 1
        assert store.jobs["job"].status == "cancelled"
        assert "job" not in store.reports

    asyncio.run(scenario())


def test_crash_after_compute_is_recovered_without_duplicate_report() -> None:
    async def scenario() -> None:
        store = FakeStore()
        store.add("job")

        def crash(point: str) -> None:
            if point == "after_compute":
                raise RuntimeError("simulated crash")

        executor = make_executor(store, TransientAnalyzer, crash_hook=crash)
        TransientAnalyzer.reset(0)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["job"].status == "running"
        assert "job" not in store.reports

        recovery = make_executor(store, TransientAnalyzer)
        recovery.start()
        assert await recovery.recover() == 1
        await recovery.wait_idle(timeout=5)
        await recovery.stop()
        assert store.jobs["job"].status == "succeeded"
        assert "job" in store.reports

    asyncio.run(scenario())


def test_crash_after_save_keeps_single_canonical_report() -> None:
    async def scenario() -> None:
        store = FakeStore()
        store.add("job")

        def crash(point: str) -> None:
            if point == "after_save":
                raise RuntimeError("simulated crash")

        TransientAnalyzer.reset(0)
        executor = make_executor(store, TransientAnalyzer, crash_hook=crash)
        executor.start()
        executor.enqueue("job")
        await executor.wait_idle(timeout=5)
        await executor.stop()
        assert store.jobs["job"].status == "succeeded"
        assert "job" in store.reports

        recovery = make_executor(store, TransientAnalyzer)
        recovery.start()
        assert await recovery.recover() == 0
        await recovery.wait_idle(timeout=5)
        await recovery.stop()
        assert len(store.reports) == 1

    asyncio.run(scenario())
