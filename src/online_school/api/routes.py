from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Header, Response, status
from fastapi.responses import JSONResponse

from online_school.jobs.errors import QueueFullError

from .auth import get_container, get_principal, require_student, require_teacher
from .container import AppContainer
from .errors import ApiError
from .schemas import (
    AnalysisRequest,
    HealthResponse,
    JobResponse,
    ReportResponse,
    SubmissionCreate,
    SubmissionResponse,
    TeacherDecisionCreate,
    TeacherDecisionResponse,
)
from .settings import Principal

router = APIRouter()


@router.post(
    "/submissions",
    response_model=SubmissionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_submission(
    payload: SubmissionCreate,
    response: Response,
    principal: Principal = Depends(require_student),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    data, status_code = await asyncio.to_thread(
        container.create_submission, principal, payload
    )
    response.status_code = status_code
    return data


@router.get("/submissions/{submission_id}", response_model=SubmissionResponse)
async def get_submission(
    submission_id: str,
    principal: Principal = Depends(get_principal),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    data = await asyncio.to_thread(container.get_submission, principal, submission_id)
    data["status"] = "stored"
    return data


@router.post(
    "/submissions/{submission_id}/analysis",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_analysis(
    submission_id: str,
    payload: AnalysisRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1),
    principal: Principal = Depends(get_principal),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    data, created = await asyncio.to_thread(
        container.request_analysis,
        principal,
        submission_id,
        payload.analyzer_id,
        payload.config,
        idempotency_key,
    )
    if created:
        try:
            container.executor.enqueue(str(data["job_id"]))
        except QueueFullError as exc:
            await asyncio.to_thread(container.delete_job, str(data["job_id"]))
            raise ApiError(
                429,
                "QUEUE_FULL",
                "Очередь заданий переполнена, сдача сохранена",
            ) from exc
        except RuntimeError as exc:
            await asyncio.to_thread(container.delete_job, str(data["job_id"]))
            raise ApiError(
                503,
                "EXECUTOR_UNAVAILABLE",
                "Исполнитель заданий недоступен, сдача сохранена",
            ) from exc
    return data


@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return await asyncio.to_thread(container.get_job, principal, job_id)


@router.get(
    "/submissions/{submission_id}/reports",
    response_model=list[ReportResponse],
)
async def get_reports(
    submission_id: str,
    principal: Principal = Depends(get_principal),
    container: AppContainer = Depends(get_container),
) -> list[dict[str, object]]:
    return await asyncio.to_thread(
        container.get_reports, principal, submission_id
    )


@router.post(
    "/reports/{report_id}/decisions",
    response_model=TeacherDecisionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_teacher_decision(
    report_id: str,
    payload: TeacherDecisionCreate,
    principal: Principal = Depends(require_teacher),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return await asyncio.to_thread(
        container.create_teacher_decision,
        principal,
        report_id,
        payload.outcome,
        payload.rationale,
    )


@router.get(
    "/reports/{report_id}/decisions",
    response_model=list[TeacherDecisionResponse],
)
async def get_teacher_decisions(
    report_id: str,
    principal: Principal = Depends(get_principal),
    container: AppContainer = Depends(get_container),
) -> list[dict[str, object]]:
    return await asyncio.to_thread(
        container.get_teacher_decisions, principal, report_id
    )


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def cancel_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return await container.cancel_job(principal, job_id)


@router.get("/diagnostics/summary")
async def diagnostics_summary(
    principal: Principal = Depends(require_teacher),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    return await asyncio.to_thread(container.diagnostics_summary, principal)


@router.get("/health/live", response_model=HealthResponse)
async def health_live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", response_model=HealthResponse)
async def health_ready(
    container: AppContainer = Depends(get_container),
) -> JSONResponse:
    if await asyncio.to_thread(container.ready):
        return JSONResponse(status_code=200, content={"status": "ready"})
    return JSONResponse(status_code=503, content={"status": "not_ready"})
