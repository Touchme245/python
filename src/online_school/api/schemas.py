from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SubmissionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submission_id: str = Field(min_length=1)
    student_id: str | None = None
    assignment_id: str = Field(min_length=1)
    submitted_at: datetime
    text: str
    code: str
    ai_declaration: bool | dict[str, Any]


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analyzer_id: str = "length"
    config: dict[str, Any] = Field(default_factory=dict)


class SubmissionResponse(BaseModel):
    submission_id: str
    student_id: str
    assignment_id: str
    submitted_at: str
    content_hash: str
    status: str


class JobResponse(BaseModel):
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    status: str
    attempt_no: int
    created_at: str | None
    started_at: str | None
    finished_at: str | None
    duration_ms: int | None
    error_code: str | None
    error_message: str | None
    report_id: str | None


class ReportResponse(BaseModel):
    report_id: str
    job_id: str
    submission_id: str
    attempt_no: int
    canonical: bool
    analyzer_id: str
    analyzer_version: str
    rubric_feedback: list[str]
    score: float | None
    similarity: float | None
    evidence: list[dict[str, Any]]
    metadata: dict[str, Any]
    created_at: str | None


class HealthResponse(BaseModel):
    status: str
