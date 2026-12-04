from __future__ import annotations

import threading
from datetime import datetime, timezone

from online_school.contracts import AnalysisContext, AnalysisReport
from online_school.domain import Submission
from online_school.jobs.errors import AnalyzerTransientError


class ControlledAnalyzer:
    analyzer_id = "controlled"
    analyzer_version = "1.0.0"
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()
    active = 0
    max_active = 0
    calls = 0
    transient_failures = 0

    @classmethod
    def reset(cls) -> None:
        with cls.lock:
            cls.started.clear()
            cls.release.clear()
            cls.active = 0
            cls.max_active = 0
            cls.calls = 0
            cls.transient_failures = 0

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        with type(self).lock:
            type(self).calls += 1
            type(self).active += 1
            type(self).max_active = max(type(self).max_active, type(self).active)
            type(self).started.set()
        type(self).release.wait(10)
        with type(self).lock:
            type(self).active -= 1
            should_fail = type(self).transient_failures > 0
            if should_fail:
                type(self).transient_failures -= 1
        if should_fail:
            raise AnalyzerTransientError("controlled transient failure")
        return AnalysisReport(
            submission.submission_id,
            self.analyzer_id,
            self.analyzer_version,
            rubric_feedback=("controlled",),
            metadata={"controlled": True},
        )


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
