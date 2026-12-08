from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from online_school.api.app import create_app
from online_school.api.models import JobRow
from online_school.api.settings import ApiSettings

STUDENT = {"Authorization": "Bearer student-token-alice"}


@pytest.fixture
def client(tmp_path: Path):
    settings = ApiSettings(
        database_url=f"sqlite:///{tmp_path / 'resilience.db'}",
        create_schema=True,
        concurrency_limit=1,
        queue_limit=5,
        job_timeout_seconds=5.0,
        max_attempts=2,
        retry_base_seconds=0.0,
        retry_jitter_seconds=0.0,
        log_level="INFO",
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def submission_payload(code: str = "def solve(x):\n    return x + 1\n") -> dict[str, object]:
    return {
        "submission_id": "submission-1",
        "assignment_id": "lab-01",
        "submitted_at": "2026-01-01T00:00:00+00:00",
        "text": "Explanation",
        "code": code,
        "ai_declaration": False,
    }


def wait_for_job(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = client.get(f"/jobs/{job_id}", headers=STUDENT)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in {"succeeded", "failed", "timed_out", "cancelled"}:
            return body
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_readiness_and_liveness_split_when_database_is_down(
    client: TestClient,
) -> None:
    container = client.app.state.container

    def broken_session_factory():
        raise OperationalError("SELECT 1", {}, Exception("database is down"))

    container.session_factory = broken_session_factory
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 503
    response = client.get("/submissions/unknown", headers=STUDENT)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_invalid_schema_is_rejected_before_a_job_is_created(
    client: TestClient,
) -> None:
    payload = submission_payload()
    del payload["code"]
    response = client.post("/submissions", headers=STUDENT, json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    container = client.app.state.container
    with container.session_factory() as session:
        jobs = session.scalar(select(func.count()).select_from(JobRow))
    assert jobs == 0


def test_commit_error_returns_503_and_rolls_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failed_commit(self: Session) -> None:
        raise OperationalError("COMMIT", {}, Exception("commit failed"))

    with monkeypatch.context() as context:
        context.setattr(Session, "commit", failed_commit)
        response = client.post("/submissions", headers=STUDENT, json=submission_payload())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert client.get("/submissions/submission-1", headers=STUDENT).status_code == 404


def test_concurrent_idempotent_requests_create_one_job(
    client: TestClient,
) -> None:
    created = client.post("/submissions", headers=STUDENT, json=submission_payload())
    assert created.status_code == 201
    container = client.app.state.container
    principal = container.settings.auth_tokens["student-token-alice"]
    barrier = threading.Barrier(2)

    def request() -> tuple[dict, bool]:
        barrier.wait(timeout=5)
        return container.request_analysis(
            principal,
            "submission-1",
            "length",
            {},
            "race-key",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result(timeout=15) for future in [pool.submit(request), pool.submit(request)]]

    assert results[0][0]["job_id"] == results[1][0]["job_id"]
    with container.session_factory() as session:
        count = session.scalar(
            select(func.count())
            .select_from(JobRow)
            .where(JobRow.idempotency_key == "race-key")
        )
    assert count == 1


def test_job_logs_are_structured_and_do_not_leak_code(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="online_school")
    secret = "SECRET_SUBMISSION_CODE_123"
    created = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(code=secret),
    )
    assert created.status_code == 201
    response = client.post(
        "/submissions/submission-1/analysis",
        headers={**STUDENT, "Idempotency-Key": "log-key"},
        json={"analyzer_id": "length"},
    )
    assert response.status_code == 202
    wait_for_job(client, response.json()["job_id"])

    records = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "job_state"
    ]
    assert records
    record = records[-1]
    assert record.status == "succeeded"
    assert record.job_id == response.json()["job_id"]
    assert record.correlation_id
    assert record.attempt_no == 1
    assert record.duration_ms >= 0
    assert record.analyzer_version == "1.0.0"
    assert hasattr(record, "error_code")
    assert secret not in record.getMessage()
    assert secret not in str(record.__dict__)
    assert "student-token-alice" not in str(record.__dict__)
