from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from online_school.api.app import create_app
from online_school.api.settings import ApiSettings

STUDENT = {"Authorization": "Bearer student-token-alice"}
BOB = {"Authorization": "Bearer student-token-bob"}
TEACHER_1 = {"Authorization": "Bearer teacher-token-1"}
TEACHER_2 = {"Authorization": "Bearer teacher-token-2"}


@pytest.fixture
def client(tmp_path: Path):
    settings = ApiSettings(
        database_url=f"sqlite:///{tmp_path / 'api.db'}",
        create_schema=True,
        seed_demo=True,
        concurrency_limit=2,
        queue_limit=5,
        job_timeout_seconds=5.0,
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def submission_payload(
    submission_id: str = "submission-1",
    assignment_id: str = "lab-01",
    code: str = "def solve(x):\n    return x + 1\n",
    student_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "submission_id": submission_id,
        "assignment_id": assignment_id,
        "submitted_at": "2026-01-01T00:00:00+00:00",
        "text": "Explanation",
        "code": code,
        "ai_declaration": False,
    }
    if student_id is not None:
        payload["student_id"] = student_id
    return payload


def wait_for_job(client: TestClient, job_id: str, headers: dict[str, str]) -> dict:
    for _ in range(100):
        response = client.get(f"/jobs/{job_id}", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in {"succeeded", "failed", "timed_out", "cancelled"}:
            return body
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_health_and_authentication(client: TestClient) -> None:
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 200
    assert client.get("/submissions/submission-1").status_code == 401
    response = client.post(
        "/submissions",
        headers=TEACHER_1,
        json=submission_payload(),
    )
    assert response.status_code == 403


def test_submission_intake_duplicate_conflict_and_access(client: TestClient) -> None:
    first = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(),
    )
    assert first.status_code == 201, first.text
    assert first.json()["status"] == "accepted"

    duplicate = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(),
    )
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["status"] == "duplicate"

    conflict = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(code="print('different')\n"),
    )
    assert conflict.status_code == 409

    assert client.get("/submissions/submission-1", headers=STUDENT).status_code == 200
    assert client.get("/submissions/submission-1", headers=BOB).status_code == 404
    assert client.get("/submissions/submission-1", headers=TEACHER_1).status_code == 200
    assert client.get("/submissions/submission-1", headers=TEACHER_2).status_code == 404


def test_student_cannot_submit_for_another_student(client: TestClient) -> None:
    response = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(student_id="bob"),
    )
    assert response.status_code == 403


def test_analysis_idempotency_reports_and_access(client: TestClient) -> None:
    created = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(),
    )
    assert created.status_code == 201

    missing_key = client.post(
        "/submissions/submission-1/analysis",
        headers=STUDENT,
        json={"analyzer_id": "length"},
    )
    assert missing_key.status_code == 422

    first = client.post(
        "/submissions/submission-1/analysis",
        headers={**STUDENT, "Idempotency-Key": "analysis-key-1"},
        json={"analyzer_id": "length"},
    )
    assert first.status_code == 202, first.text
    job_id = first.json()["job_id"]
    finished = wait_for_job(client, job_id, STUDENT)
    assert finished["status"] == "succeeded"
    assert finished["report_id"]

    repeated = client.post(
        "/submissions/submission-1/analysis",
        headers={**STUDENT, "Idempotency-Key": "analysis-key-1"},
        json={"analyzer_id": "length"},
    )
    assert repeated.status_code == 202
    assert repeated.json()["job_id"] == job_id

    conflict = client.post(
        "/submissions/submission-1/analysis",
        headers={**STUDENT, "Idempotency-Key": "analysis-key-1"},
        json={"analyzer_id": "template"},
    )
    assert conflict.status_code == 409

    unknown = client.post(
        "/submissions/submission-1/analysis",
        headers={**STUDENT, "Idempotency-Key": "analysis-key-2"},
        json={"analyzer_id": "unknown"},
    )
    assert unknown.status_code == 400

    reports = client.get("/submissions/submission-1/reports", headers=STUDENT)
    assert reports.status_code == 200
    assert len(reports.json()) == 1
    report = reports.json()[0]
    assert report["analyzer_id"] == "length"
    assert report["score"] is None
    assert report["rubric_feedback"]

    assert client.get(f"/jobs/{job_id}", headers=TEACHER_1).status_code == 200
    assert client.get(f"/jobs/{job_id}", headers=TEACHER_2).status_code == 404
    assert client.get(f"/jobs/{job_id}", headers=BOB).status_code == 404
    assert (
        client.get("/submissions/submission-1/reports", headers=BOB).status_code
        == 404
    )


def test_teacher_of_other_assignment_cannot_analyze(client: TestClient) -> None:
    created = client.post(
        "/submissions",
        headers=STUDENT,
        json=submission_payload(submission_id="lab2-submission", assignment_id="lab-02"),
    )
    assert created.status_code == 201
    response = client.post(
        "/submissions/lab2-submission/analysis",
        headers={**TEACHER_1, "Idempotency-Key": "wrong-teacher"},
        json={"analyzer_id": "length"},
    )
    assert response.status_code == 404
    own = client.post(
        "/submissions/lab2-submission/analysis",
        headers={**STUDENT, "Idempotency-Key": "own-lab2"},
        json={"analyzer_id": "length"},
    )
    assert own.status_code == 202
    wait_for_job(client, own.json()["job_id"], STUDENT)


def test_diagnostics_summary_is_teacher_only(client: TestClient) -> None:
    assert client.get("/diagnostics/summary", headers=STUDENT).status_code == 403
    response = client.get("/diagnostics/summary", headers=TEACHER_1)
    assert response.status_code == 200
    assert "jobs_by_status" in response.json()
