from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class SimilarityConfig:
    method: str = "token"
    ngram_size: int = 3
    threshold: float = 0.55
    index_version: str = "token-index-v1"
    exclude_template_lines: bool = True

    def __post_init__(self) -> None:
        if self.method not in {"token", "ast"}:
            raise ValueError("method должен быть token или ast")
        if self.ngram_size < 1:
            raise ValueError("ngram_size должен быть положительным")
        if not 0.0 <= self.threshold <= 1.0:
            raise ValueError("threshold должен быть в диапазоне от 0 до 1")
        if not self.index_version.strip():
            raise ValueError("index_version не должен быть пустым")

    def cache_key(self) -> tuple[Any, ...]:
        return (
            self.method,
            self.ngram_size,
            self.threshold,
            self.index_version,
            self.exclude_template_lines,
        )


@dataclass(frozen=True, slots=True)
class SubmissionRecord:
    submission_id: str
    student_id: str
    assignment_id: str
    code: str
    family_id: str
    version: int = 1
    template_lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PairLabel:
    left_id: str
    right_id: str
    derivation_relation: bool
    template_only: bool
    split: str


@dataclass(frozen=True, slots=True)
class Evidence:
    left_start: int
    left_end: int
    right_start: int
    right_end: int
    kind: str
    detail: str


@dataclass(frozen=True, slots=True)
class SimilarityResult:
    left_id: str
    right_id: str
    assignment_id: str
    method: str
    score: float | None
    status: str
    review_required: bool
    evidence: tuple[Evidence, ...] = ()
    template_matches: int = 0
    template_only: bool = False
    error: str | None = None
