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
        database_url=f"sqlite:///{tmp_path / 'decisions.db'}",
        create_schema=True,
        concurrency_limit=1,
        queue_limit=5,
        job_timeout_seconds=5.0,
        log_level="WARNING",
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def submission_payload() -> dict[str, object]:
    return {
        "submission_id": "submission-1",
        "assignment_id": "lab-01",
        "submitted_at": "2026-01-01T00:00:00+00:00",
        "text": "Объяснение решения",
        "code": "def solve(x):\n    return x + 1\n",
        "ai_declaration": {
            "used": True,
            "declaration": "Использовал AI для проверки синтаксиса",
        },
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


def analyze(client: TestClient) -> dict:
    created = client.post("/submissions", headers=STUDENT, json=submission_payload())
    assert created.status_code == 201, created.text
    response = client.post(
        "/submissions/submission-1/analysis",
        headers={**STUDENT, "Idempotency-Key": "analysis-key"},
        json={"analyzer_id": "ai-declaration"},
    )
    assert response.status_code == 202, response.text
    finished = wait_for_job(client, response.json()["job_id"])
    assert finished["status"] == "succeeded"
    reports = client.get("/submissions/submission-1/reports", headers=STUDENT)
    assert reports.status_code == 200
    return reports.json()[0]


def test_teacher_decision_history_and_access(client: TestClient) -> None:
    report = analyze(client)
    report_id = report["report_id"]
    assert "outcome" not in report

    assert (
        client.get(f"/reports/{report_id}/decisions", headers=STUDENT).json()
        == []
    )

    student_attempt = client.post(
        f"/reports/{report_id}/decisions",
        headers=STUDENT,
        json={"outcome": "no_issue", "rationale": ""},
    )
    assert student_attempt.status_code == 403

    foreign_teacher = client.post(
        f"/reports/{report_id}/decisions",
        headers=TEACHER_2,
        json={"outcome": "no_issue", "rationale": ""},
    )
    assert foreign_teacher.status_code == 404

    missing_rationale = client.post(
        f"/reports/{report_id}/decisions",
        headers=TEACHER_1,
        json={"outcome": "policy_violation", "rationale": "   "},
    )
    assert missing_rationale.status_code == 422
    assert missing_rationale.json()["error"]["code"] == "RATIONALE_REQUIRED"

    first = client.post(
        f"/reports/{report_id}/decisions",
        headers=TEACHER_1,
        json={
            "outcome": "needs_clarification",
            "rationale": "Нужно пояснить, как использовался AI",
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/reports/{report_id}/decisions",
        headers=TEACHER_1,
        json={
            "outcome": "policy_violation",
            "rationale": "Декларация не соответствует требованиям задания",
        },
    )
    assert second.status_code == 201, second.text
    assert first.json()["decision_id"] != second.json()["decision_id"]

    history = client.get(f"/reports/{report_id}/decisions", headers=STUDENT)
    assert history.status_code == 200
    assert {item["outcome"] for item in history.json()} == {
        "needs_clarification",
        "policy_violation",
    }
    assert all(item["teacher_id"] == "teacher-1" for item in history.json())
    assert all(item["report_id"] == report_id for item in history.json())

    assert (
        client.get(f"/reports/{report_id}/decisions", headers=BOB).status_code
        == 404
    )
    assert (
        client.get(f"/reports/{report_id}/decisions", headers=TEACHER_2).status_code
        == 404
    )
    own = client.get(f"/reports/{report_id}/decisions", headers=TEACHER_1)
    assert own.status_code == 200
    assert len(own.json()) == 2


def test_analyzer_does_not_create_teacher_decision(client: TestClient) -> None:
    report = analyze(client)
    decisions = client.get(
        f"/reports/{report['report_id']}/decisions", headers=STUDENT
    )
    assert decisions.status_code == 200
    assert decisions.json() == []
