from __future__ import annotations

import asyncio
import json
import os
import platform
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from online_school.analysis_service import AnalysisService, AnalyzerRegistry
from online_school.contracts import AnalysisContext, AnalysisReport, Assignment
from online_school.domain import Submission
from online_school.jobs.executor import (
    ExecutorSettings,
    JobContext,
    JobExecutor,
    JobState,
)

DELAY_SECONDS = 0.02
DELAY_JOBS = 20
CPU_ITERATIONS = 250_000
CPU_TASKS = 8


def cpu_work(iterations: int) -> int:
    value = 0
    for index in range(iterations):
        value = (value * 1103515245 + index) & 0x7FFFFFFF
    return value


def delayed_work(delay: float) -> float:
    time.sleep(delay)
    return delay


class DelayAnalyzer:
    analyzer_id = "delay"
    analyzer_version = "1.0.0"

    def analyze(
        self, submission: Submission, context: AnalysisContext
    ) -> AnalysisReport:
        time.sleep(DELAY_SECONDS)
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            rubric_feedback=("delayed",),
        )


class MemoryStore:
    def __init__(self) -> None:
        self.jobs: dict[str, JobState] = {}
        self.reports: dict[str, AnalysisReport] = {}
        self.lock = threading.Lock()

    def add(self, job_id: str) -> None:
        with self.lock:
            self.jobs[job_id] = JobState(
                job_id,
                "submission",
                "hash",
                "delay",
                "config",
                "queued",
                1,
            )

    def get_job(self, job_id: str) -> JobState | None:
        with self.lock:
            return self.jobs.get(job_id)

    def mark_running(
        self, job_id: str, attempt_no: int, started_at: datetime
    ) -> bool:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "queued":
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
        raise AssertionError("retry is not used in this benchmark")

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
            if job is not None:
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
        return []


def make_submission() -> Submission:
    return Submission(
        "submission",
        "student",
        "assignment",
        datetime.now(timezone.utc),
        "text",
        "code",
        False,
        "hash",
    )


async def run_executor(job_count: int, concurrency: int, queue_limit: int) -> dict[str, object]:
    store = MemoryStore()
    for index in range(job_count):
        store.add(f"job-{index}")
    registry = AnalyzerRegistry({"delay": DelayAnalyzer})
    service = AnalysisService(registry)
    submission = make_submission()
    assignment = Assignment("assignment", "Benchmark")

    def load_context(job_id: str) -> JobContext | None:
        state = store.get_job(job_id)
        if state is None:
            return None
        return JobContext(state, submission, assignment)

    executor = JobExecutor(
        store,
        service,
        load_context,
        ExecutorSettings(
            concurrency_limit=concurrency,
            queue_limit=queue_limit,
            timeout_seconds=10.0,
            max_attempts=1,
            retry_base_seconds=0,
        ),
    )
    started = time.perf_counter()
    executor.start()
    for index in range(job_count):
        executor.enqueue(f"job-{index}")
    await executor.wait_idle(timeout=60)
    wall = time.perf_counter() - started
    await executor.stop()
    statuses = [job.status for job in store.jobs.values()]
    errors = sum(1 for status in statuses if status != "succeeded")
    return {
        "jobs": job_count,
        "concurrency": concurrency,
        "queue_limit": queue_limit,
        "wall_time_seconds": round(wall, 4),
        "throughput_jobs_per_second": round(job_count / wall, 2),
        "errors": errors,
        "statuses": {status: statuses.count(status) for status in sorted(set(statuses))},
    }


def run_thread_benchmark(tasks: int, workers: int) -> dict[str, object]:
    items = [DELAY_SECONDS] * tasks
    sequential_started = time.perf_counter()
    sequential = [delayed_work(item) for item in items]
    sequential_wall = time.perf_counter() - sequential_started

    threaded_started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        threaded = list(pool.map(delayed_work, items))
    threaded_wall = time.perf_counter() - threaded_started

    return {
        "tasks": tasks,
        "workers": workers,
        "delay_seconds": DELAY_SECONDS,
        "sequential_wall_seconds": round(sequential_wall, 4),
        "threaded_wall_seconds": round(threaded_wall, 4),
        "speedup": round(sequential_wall / threaded_wall, 2),
        "results_match": sequential == threaded,
    }


def run_process_benchmark(tasks: int, workers: int) -> dict[str, object]:
    items = [CPU_ITERATIONS] * tasks
    sequential_started = time.perf_counter()
    sequential = [cpu_work(item) for item in items]
    sequential_wall = time.perf_counter() - sequential_started

    process_started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        parallel = list(pool.map(cpu_work, items))
    process_wall = time.perf_counter() - process_started

    return {
        "tasks": tasks,
        "workers": workers,
        "iterations_per_task": CPU_ITERATIONS,
        "sequential_wall_seconds": round(sequential_wall, 4),
        "process_wall_seconds": round(process_wall, 4),
        "speedup": round(sequential_wall / process_wall, 2),
        "results_match": sequential == parallel,
    }


def environment() -> dict[str, object]:
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
    }


async def collect() -> dict[str, object]:
    sequential_executor = await run_executor(DELAY_JOBS, 1, DELAY_JOBS)
    concurrent_executor = await run_executor(DELAY_JOBS, 3, DELAY_JOBS)
    thread_benchmark = run_thread_benchmark(DELAY_JOBS, 4)
    process_benchmark = run_process_benchmark(CPU_TASKS, 3)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": environment(),
        "load_model": {
            "executor_jobs": DELAY_JOBS,
            "executor_delay_seconds": DELAY_SECONDS,
            "executor_queue_limit": DELAY_JOBS,
            "thread_tasks": DELAY_JOBS,
            "thread_workers": 4,
            "process_tasks": CPU_TASKS,
            "process_workers": 3,
            "cpu_iterations_per_task": CPU_ITERATIONS,
        },
        "executor_sequential": sequential_executor,
        "executor_concurrent": concurrent_executor,
        "executor_speedup": round(
            sequential_executor["wall_time_seconds"]
            / concurrent_executor["wall_time_seconds"],
            2,
        ),
        "threaded_delayed_source": thread_benchmark,
        "process_cpu_analyzer": process_benchmark,
        "notes": [
            "DelayAnalyzer models an I/O-bound adapter and releases the GIL in sleep.",
            "The CPU benchmark uses pure Python arithmetic and a process pool.",
            "Wall time includes executor start, enqueue, and wait_idle overhead.",
            "Measurements are single-run observations for the local environment.",
        ],
    }


def main() -> None:
    report = asyncio.run(collect())
    target = ROOT / "reports" / "lab3_experiment.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nSaved to {target}")


if __name__ == "__main__":
    main()
