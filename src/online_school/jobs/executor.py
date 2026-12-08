from __future__ import annotations

import asyncio
import inspect
import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Protocol

from online_school.analysis_service import AnalysisService
from online_school.contracts import AnalysisContext, AnalysisReport, Assignment
from online_school.domain import Submission
from online_school.sources import InMemorySubmissionSource

from .errors import (
    AnalyzerPermanentError,
    AnalyzerTransientError,
    JobConflictError,
    JobNotFoundError,
    QueueFullError,
)


@dataclass(frozen=True, slots=True)
class JobState:
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    status: str
    attempt_no: int
    error_code: str | None = None
    error_message: str | None = None
    correlation_id: str = ""
    analyzer_version: str = ""
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class JobContext:
    state: JobState
    submission: Submission
    assignment: Assignment


@dataclass(frozen=True, slots=True)
class ExecutorSettings:
    concurrency_limit: int = 3
    queue_limit: int = 10
    timeout_seconds: float = 30.0
    max_attempts: int = 3
    retry_base_seconds: float = 0.25
    retry_jitter_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.concurrency_limit < 1:
            raise ValueError("concurrency_limit должен быть положительным")
        if self.queue_limit < 1:
            raise ValueError("queue_limit должен быть положительным")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds должен быть положительным")
        if self.max_attempts < 1:
            raise ValueError("max_attempts должен быть положительным")
        if self.retry_base_seconds < 0:
            raise ValueError("retry_base_seconds не должен быть отрицательным")
        if self.retry_jitter_seconds < 0:
            raise ValueError("retry_jitter_seconds не должен быть отрицательным")


@dataclass(frozen=True, slots=True)
class AttemptOutcome:
    report: AnalysisReport | None = None
    error_code: str | None = None
    error_message: str | None = None
    transient: bool = False
    duration_ms: int = 0
    skipped: bool = False


class JobStore(Protocol):
    def get_job(self, job_id: str) -> JobState | None: ...
    def mark_running(self, job_id: str, attempt_no: int, started_at: datetime) -> bool: ...
    def record_retry(
        self,
        job_id: str,
        attempt_no: int,
        error_code: str,
        error_message: str,
        duration_ms: int,
    ) -> None: ...
    def complete_success(
        self,
        job_id: str,
        attempt_no: int,
        report: AnalysisReport,
        duration_ms: int,
    ) -> str | None: ...
    def complete_failure(
        self,
        job_id: str,
        attempt_no: int,
        status: str,
        error_code: str,
        error_message: str,
        duration_ms: int,
    ) -> None: ...
    def recover_incomplete(self) -> list[str]: ...


class JobExecutor:
    def __init__(
        self,
        store: JobStore,
        analysis_service: AnalysisService,
        load_context: Callable[[str], JobContext | None],
        settings: ExecutorSettings | None = None,
        logger: logging.Logger | None = None,
        crash_hook: Callable[[str], None] | None = None,
        sleep: Callable[[float], object] | None = None,
        random_source: random.Random | None = None,
    ) -> None:
        self._store = store
        self._analysis_service = analysis_service
        self._load_context = load_context
        self._settings = settings or ExecutorSettings()
        self._logger = logger or logging.getLogger(__name__)
        self._crash_hook = crash_hook
        self._sleep = sleep or asyncio.sleep
        self._random = random_source or random.Random()
        self._queue: asyncio.Queue[str] = asyncio.Queue(
            maxsize=self._settings.queue_limit
        )
        self._thread_pool = ThreadPoolExecutor(
            max_workers=self._settings.concurrency_limit,
            thread_name_prefix="analysis",
        )
        self._workers: list[asyncio.Task[None]] = []
        self._in_flight: set[str] = set()
        self._execution_tasks: dict[str, asyncio.Task[None]] = {}
        self._retry_tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._done_events: dict[str, asyncio.Event] = {}
        self._started = False
        self._stopping = False

    @property
    def started(self) -> bool:
        return self._started

    @property
    def active_jobs(self) -> int:
        return len(self._execution_tasks)

    @property
    def queued_jobs(self) -> int:
        return self._queue.qsize()

    def start(self) -> None:
        if self._started:
            return
        self._stopping = False
        self._workers = [
            asyncio.create_task(self._worker(), name=f"analysis-worker-{index}")
            for index in range(self._settings.concurrency_limit)
        ]
        self._started = True

    async def stop(self) -> None:
        if not self._started:
            return
        self._stopping = True
        for task in list(self._retry_tasks.values()):
            task.cancel()
        for worker in self._workers:
            worker.cancel()
        await asyncio.gather(
            *self._workers, *self._retry_tasks.values(), return_exceptions=True
        )
        self._workers.clear()
        self._retry_tasks.clear()
        await asyncio.to_thread(
            self._thread_pool.shutdown, wait=True, cancel_futures=True
        )
        self._started = False

    def enqueue(self, job_id: str) -> None:
        if not self._started:
            raise RuntimeError("Исполнитель не запущен")
        try:
            self._queue.put_nowait(job_id)
        except asyncio.QueueFull as exc:
            raise QueueFullError("Очередь заданий переполнена") from exc

    async def wait_idle(self, timeout: float | None = None) -> None:
        async def wait_until_idle() -> None:
            while True:
                if (
                    self._queue.qsize() == 0
                    and not self._in_flight
                    and not self._execution_tasks
                    and not self._retry_tasks
                ):
                    return
                await asyncio.sleep(0.005)

        if timeout is None:
            await wait_until_idle()
        else:
            await asyncio.wait_for(wait_until_idle(), timeout=timeout)

    async def recover(self) -> int:
        if not self._started:
            raise RuntimeError("Исполнитель не запущен")
        job_ids = await asyncio.to_thread(self._store.recover_incomplete)
        for job_id in job_ids:
            await self._queue.put(job_id)
        if job_ids:
            self._logger.info(
                "incomplete jobs recovered",
                extra={"event": "recovery", "recovered": len(job_ids)},
            )
        return len(job_ids)

    async def cancel(self, job_id: str) -> JobState:
        state = await asyncio.to_thread(self._store.get_job, job_id)
        if state is None:
            raise JobNotFoundError(job_id)
        if state.status in {"queued", "retrying"}:
            retry_task = self._retry_tasks.pop(job_id, None)
            if retry_task is not None:
                retry_task.cancel()
            await asyncio.to_thread(
                self._store.complete_failure,
                job_id,
                state.attempt_no,
                "cancelled",
                "JOB_CANCELLED",
                "Задание отменено до запуска",
                0,
            )
            return await self._refresh_state(job_id, state)
        if state.status == "running":
            cancel_event = self._cancel_events.get(job_id)
            if cancel_event is not None:
                cancel_event.set()
            execution = self._execution_tasks.get(job_id)
            if execution is not None:
                execution.cancel()
            done = self._done_events.get(job_id)
            if done is not None:
                try:
                    await asyncio.wait_for(done.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    await asyncio.to_thread(
                        self._store.complete_failure,
                        job_id,
                        state.attempt_no,
                        "cancelled",
                        "JOB_CANCELLED",
                        "Задание отменено, но адаптер не завершился сразу",
                        0,
                    )
            else:
                await asyncio.to_thread(
                    self._store.complete_failure,
                    job_id,
                    state.attempt_no,
                    "cancelled",
                    "JOB_CANCELLED",
                    "Задание отменено",
                    0,
                )
            return await self._refresh_state(job_id, state)
        raise JobConflictError(f"Задание уже завершено: {state.status}")

    async def _refresh_state(self, job_id: str, fallback: JobState) -> JobState:
        current = await asyncio.to_thread(self._store.get_job, job_id)
        return current if current is not None else fallback

    async def _worker(self) -> None:
        while True:
            job_id = await self._queue.get()
            self._in_flight.add(job_id)
            try:
                await self._execute(job_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                self._logger.exception("job worker failed", extra={"job_id": job_id})
            finally:
                self._in_flight.discard(job_id)
                self._queue.task_done()

    async def _execute(self, job_id: str) -> None:
        state = await asyncio.to_thread(self._store.get_job, job_id)
        if state is None or state.status != "queued":
            return
        context = await asyncio.to_thread(self._load_context, job_id)
        if context is None:
            await asyncio.to_thread(
                self._store.complete_failure,
                job_id,
                state.attempt_no,
                "failed",
                "JOB_CONTEXT_MISSING",
                "Сдача или задание не найдены",
                0,
            )
            return
        cancel_event = threading.Event()
        done_event = asyncio.Event()
        self._cancel_events[job_id] = cancel_event
        self._done_events[job_id] = done_event
        started = time.perf_counter()
        attempt_no = state.attempt_no
        try:
            while True:
                attempt_context = replace(
                    context,
                    state=replace(context.state, attempt_no=attempt_no),
                )
                execution = asyncio.create_task(
                    self._run_in_pool(self._run_attempt, attempt_context, cancel_event)
                )
                self._execution_tasks[job_id] = execution
                try:
                    outcome = await asyncio.wait_for(
                        execution,
                        timeout=self._settings.timeout_seconds,
                    )
                except asyncio.TimeoutError:
                    cancel_event.set()
                    execution.cancel()
                    await asyncio.gather(execution, return_exceptions=True)
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    await asyncio.to_thread(
                        self._store.complete_failure,
                        job_id,
                        attempt_no,
                        "timed_out",
                        "JOB_TIMEOUT",
                        "Превышен тайм-аут анализа",
                        duration_ms,
                    )
                    self._log_job(
                        state,
                        status="timed_out",
                        attempt_no=attempt_no,
                        duration_ms=duration_ms,
                        error_code="JOB_TIMEOUT",
                    )
                    return
                except asyncio.CancelledError:
                    cancel_event.set()
                    execution.cancel()
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    status = "interrupted" if self._stopping else "cancelled"
                    code = "JOB_INTERRUPTED" if self._stopping else "JOB_CANCELLED"
                    message = (
                        "Исполнитель остановлен во время анализа"
                        if self._stopping
                        else "Задание отменено во время анализа"
                    )
                    await asyncio.shield(
                        asyncio.to_thread(
                            self._store.complete_failure,
                            job_id,
                            attempt_no,
                            status,
                            code,
                            message,
                            duration_ms,
                        )
                    )
                    self._log_job(
                        state,
                        status=status,
                        attempt_no=attempt_no,
                        duration_ms=duration_ms,
                        error_code=code,
                    )
                    if self._stopping:
                        raise
                    return
                finally:
                    self._execution_tasks.pop(job_id, None)

                if outcome.skipped:
                    return
                if outcome.report is not None:
                    report_id = await asyncio.to_thread(
                        self._store.complete_success,
                        job_id,
                        attempt_no,
                        outcome.report,
                        outcome.duration_ms,
                    )
                    self._log_job(
                        state,
                        status="succeeded",
                        attempt_no=attempt_no,
                        duration_ms=outcome.duration_ms,
                        report_id=report_id,
                    )
                    if self._crash_hook is not None:
                        self._crash_hook("after_save")
                    return
                if (
                    outcome.transient
                    and attempt_no < self._settings.max_attempts
                ):
                    next_attempt = attempt_no + 1
                    await asyncio.to_thread(
                        self._store.record_retry,
                        job_id,
                        next_attempt,
                        outcome.error_code or "ANALYZER_TRANSIENT",
                        outcome.error_message or "Временная ошибка анализатора",
                        outcome.duration_ms,
                    )
                    self._log_job(
                        state,
                        status="retrying",
                        attempt_no=attempt_no,
                        duration_ms=outcome.duration_ms,
                        error_code=outcome.error_code,
                        next_attempt_no=next_attempt,
                    )
                    delay = self._retry_delay(next_attempt)
                    if delay:
                        sleeper = asyncio.create_task(
                            self._wait_retry_delay(delay)
                        )
                        self._retry_tasks[job_id] = sleeper
                        try:
                            await sleeper
                        except asyncio.CancelledError:
                            if self._stopping:
                                duration_ms = int(
                                    (time.perf_counter() - started) * 1000
                                )
                                await asyncio.shield(
                                    asyncio.to_thread(
                                        self._store.complete_failure,
                                        job_id,
                                        attempt_no,
                                        "interrupted",
                                        "JOB_INTERRUPTED",
                                        "Исполнитель остановлен во время паузы",
                                        duration_ms,
                                    )
                                )
                                raise
                            return
                        finally:
                            self._retry_tasks.pop(job_id, None)
                    attempt_no = next_attempt
                    continue
                await asyncio.to_thread(
                    self._store.complete_failure,
                    job_id,
                    attempt_no,
                    "failed",
                    outcome.error_code or "ANALYZER_ERROR",
                    outcome.error_message or "Ошибка анализатора",
                    outcome.duration_ms,
                )
                self._log_job(
                    state,
                    status="failed",
                    attempt_no=attempt_no,
                    duration_ms=outcome.duration_ms,
                    error_code=outcome.error_code,
                )
                return
        finally:
            self._cancel_events.pop(job_id, None)
            self._done_events.pop(job_id, None)
            done_event.set()

    async def _run_in_pool(self, function: Callable[..., AttemptOutcome], *args: object) -> AttemptOutcome:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._thread_pool, function, *args)

    def _run_attempt(
        self, context: JobContext, cancel_event: threading.Event
    ) -> AttemptOutcome:
        if not self._store.mark_running(
            context.state.job_id,
            context.state.attempt_no,
            datetime.now(timezone.utc),
        ):
            return AttemptOutcome(skipped=True)
        started = time.perf_counter()
        try:
            report = self._analyze(context)
        except AnalyzerPermanentError as exc:
            return AttemptOutcome(
                error_code="ANALYZER_PERMANENT",
                error_message=self._short(str(exc)),
                transient=False,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except AnalyzerTransientError as exc:
            return AttemptOutcome(
                error_code="ANALYZER_TRANSIENT",
                error_message=self._short(str(exc)),
                transient=True,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:
            return AttemptOutcome(
                error_code="ANALYZER_ERROR",
                error_message=self._short(f"{type(exc).__name__}: {exc}"),
                transient=False,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        duration_ms = int((time.perf_counter() - started) * 1000)
        if cancel_event.is_set():
            return AttemptOutcome(
                error_code="JOB_CANCELLED",
                error_message="Задание отменено во время анализа",
                transient=False,
                duration_ms=duration_ms,
            )
        if self._crash_hook is not None:
            self._crash_hook("after_compute")
        return AttemptOutcome(report=report, duration_ms=duration_ms)

    async def _wait_retry_delay(self, delay: float) -> None:
        result = self._sleep(delay)
        if inspect.isawaitable(result):
            await result

    def _retry_delay(self, attempt_no: int) -> float:
        base = self._settings.retry_base_seconds * (2 ** (attempt_no - 2))
        jitter = 0.0
        if self._settings.retry_jitter_seconds:
            jitter = self._random.uniform(
                0.0, self._settings.retry_jitter_seconds
            )
        return base + jitter

    def _log_job(
        self,
        state: JobState,
        *,
        status: str,
        attempt_no: int,
        duration_ms: int,
        error_code: str | None = None,
        report_id: str | None = None,
        next_attempt_no: int | None = None,
    ) -> None:
        self._logger.info(
            "analysis job state changed",
            extra={
                "event": "job_state",
                "correlation_id": state.correlation_id,
                "job_id": state.job_id,
                "submission_id": state.submission_id,
                "analyzer_id": state.analyzer_id,
                "attempt_no": attempt_no,
                "status": status,
                "duration_ms": duration_ms,
                "error_code": error_code,
                "analyzer_version": state.analyzer_version,
                "report_id": report_id,
                "next_attempt_no": next_attempt_no,
            },
        )

    def _analyze(self, context: JobContext) -> AnalysisReport:
        with InMemorySubmissionSource([context.submission]) as source:
            analysis_context = AnalysisContext(
                assignment=context.assignment, submission_source=source
            )
            return self._analysis_service.analyze(
                context.state.analyzer_id,
                context.submission,
                analysis_context,
            )

    @staticmethod
    def _short(value: str, limit: int = 500) -> str:
        return value if len(value) <= limit else value[: limit - 3] + "..."
