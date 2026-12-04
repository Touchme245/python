from __future__ import annotations
from dataclasses import dataclass, field
from collections.abc import Iterator
from typing import Protocol, runtime_checkable
from online_school.domain import Submission

@dataclass(frozen=True, slots=True)
class Assignment:
    assignment_id: str
    title: str
    requirements: tuple[str, ...] = ()
    allowed_templates: tuple[str, ...] = ()
    teacher_id: str = ""

@dataclass(frozen=True, slots=True)
class Evidence:
    source: str
    line_start: int
    line_end: int
    excerpt: str
    explanation: str = ""

@dataclass(frozen=True, slots=True)
class AnalysisReport:
    submission_id: str
    analyzer_id: str
    analyzer_version: str
    rubric_feedback: tuple[str, ...] = ()
    score: float | None = None
    similarity: float | None = None
    evidence: tuple[Evidence, ...] = ()
    metadata: dict[str, str | int | float | bool | None] = field(default_factory=dict)

@runtime_checkable
class SubmissionSource(Protocol):
    def __enter__(self) -> SubmissionSource: ...
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool | None: ...
    def iter_submissions(self) -> Iterator[Submission]: ...

@dataclass(frozen=True, slots=True)
class AnalysisContext:
    assignment: Assignment
    submission_source: SubmissionSource

@runtime_checkable
class Analyzer(Protocol):
    analyzer_id: str
    analyzer_version: str
    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...
