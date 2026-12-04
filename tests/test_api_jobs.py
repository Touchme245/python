from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from online_school.api.app import create_app
from online_school.api.settings import ApiSettings

from fakes import ControlledAnalyzer

STUDENT = {"Authorization": "Bearer student-token-alice"}
TEACHER_1 = {"Authorization": "Bearer teacher-token-1"}


def payload(submission_id: str, assignment_id: str = "lab-01") -> dict[str, object]:
    return {
        "submission_id": submission_id,
        "assignment_id": assignment_id,
        "submitted_at": "2026-01-01T00:00:00+00:00",
        "text": "Explanation",
        "code": "def solve(x):\n    return x + 1\n",
        "ai_declaration": False,
    }


def settings(tmp_path: Path, **overrides: object) -> ApiSettings:
    values = {
        "database_url": f"sqlite:///{tmp_path / 'api.db'}",
        "create_schema": True,
        "concurrency_limit": 1,
        "queue_limit": 1,
        "job_timeout_seconds": 5.0,
        "allowed_analyzers": ("length", "controlled"),
        "default_analyzer": "length",
        "max_attempts": 3,
        "retry_base_seconds": 0.0,
        "retry_jitter_seconds": 0.0,
    }
    values.update(overrides)
    return ApiSettings(**values)


@contextmanager
def api_client(
    selected: ApiSettings,
    crash_hook=None,
) -> Iterator[TestClient]:
    app = create_app(
        selected,
        extra_factories={"controlled": ControlledAnalyzer},
        crash_hook=crash_hook,
    )
    with TestClient(app) as client:
        yield client


def create_submission(client: TestClient, submission_id: str) -> None:
    response = client.post(
        "/submissions",
        headers=STUDENT,
        json=payload(submission_id),
    )
    assert response.status_code == 201, response.text


def request_analysis(
    client: TestClient,
    submission_id: str,
    key: str,
    analyzer_id: str = "controlled",
) -> dict:
    response = client.post(
        f"/submissions/{submission_id}/analysis",
        headers={**STUDENT, "Idempotency-Key": key},
        json={"analyzer_id": analyzer_id},
    )
    assert response.status_code == 202, response.text
    return response.json()


def wait_for_terminal(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/jobs/{job_id}", headers=STUDENT)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in {
            "succeeded",
            "failed",
            "timed_out",
            "cancelled",
            "interrupted",
        }:
            return body
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_queue_overflow_preserves_submission(tmp_path: Path) -> None:
    ControlledAnalyzer.reset()
    with api_client(settings(tmp_path, queue_limit=1)) as client:
        create_submission(client, "submission-1")
        create_submission(client, "submission-2")
        create_submission(client, "submission-3")

        first = request_analysis(client, "submission-1", "key-1")
        assert ControlledAnalyzer.started.wait(2)
        request_analysis(client, "submission-2", "key-2")
        overflow = client.post(
            "/submissions/submission-3/analysis",
            headers={**STUDENT, "Idempotency-Key": "key-3"},
            json={"analyzer_id": "controlled"},
        )
        assert overflow.status_code == 429
        assert overflow.json()["error"]["code"] == "QUEUE_FULL"
        assert (
            client.get("/submissions/submission-3", headers=STUDENT).status_code
            == 200
        )

        ControlledAnalyzer.release.set()
        assert wait_for_terminal(client, first["job_id"])["status"] == "succeeded"


def test_cancel_running_job_marks_cancelled(tmp_path: Path) -> None:
    ControlledAnalyzer.reset()
    with api_client(settings(tmp_path)) as client:
        create_submission(client, "submission-1")
        job = request_analysis(client, "submission-1", "key-1")
        assert ControlledAnalyzer.started.wait(2)
        response = client.post(
            f"/jobs/{job['job_id']}/cancel",
            headers=STUDENT,
        )
        assert response.status_code == 202, response.text
        assert response.json()["status"] == "cancelled"
        ControlledAnalyzer.release.set()
        assert (
            client.get("/submissions/submission-1/reports", headers=STUDENT).json()
            == []
        )


def test_timeout_marks_timed_out_without_report(tmp_path: Path) -> None:
    ControlledAnalyzer.reset()
    with api_client(settings(tmp_path, job_timeout_seconds=0.05)) as client:
        create_submission(client, "submission-1")
        job = request_analysis(client, "submission-1", "key-1")
        assert ControlledAnalyzer.started.wait(2)
        finished = wait_for_terminal(client, job["job_id"])
        assert finished["status"] == "timed_out"
        assert finished["error_code"] == "JOB_TIMEOUT"
        ControlledAnalyzer.release.set()
        assert (
            client.get("/submissions/submission-1/reports", headers=STUDENT).json()
            == []
        )


def test_transient_errors_are_retried_by_api_worker(tmp_path: Path) -> None:
    ControlledAnalyzer.reset()
    ControlledAnalyzer.transient_failures = 2
    ControlledAnalyzer.release.set()
    with api_client(settings(tmp_path)) as client:
        create_submission(client, "submission-1")
        job = request_analysis(client, "submission-1", "key-1")
        finished = wait_for_terminal(client, job["job_id"])
        assert finished["status"] == "succeeded"
        assert finished["attempt_no"] == 3
        assert ControlledAnalyzer.calls == 3
        reports = client.get(
            "/submissions/submission-1/reports", headers=STUDENT
        ).json()
        assert len(reports) == 1


def test_report_survives_process_restart(tmp_path: Path) -> None:
    ControlledAnalyzer.reset()
    ControlledAnalyzer.release.set()
    selected = settings(tmp_path)
    with api_client(selected) as first_client:
        create_submission(first_client, "submission-1")
        job = request_analysis(first_client, "submission-1", "key-1")
        assert wait_for_terminal(first_client, job["job_id"])["status"] == "succeeded"
        first_reports = first_client.get(
            "/submissions/submission-1/reports", headers=STUDENT
        ).json()

    restarted = settings(tmp_path, create_schema=False)
    with api_client(restarted) as second_client:
        second_reports = second_client.get(
            "/submissions/submission-1/reports", headers=STUDENT
        ).json()
        assert second_reports == first_reports
        assert (
            second_client.get(
                f"/jobs/{job['job_id']}", headers=TEACHER_1
            ).status_code
            == 200
        )


def test_crash_after_compute_is_recovered_after_restart(tmp_path: Path) -> None:
    ControlledAnalyzer.reset()
    ControlledAnalyzer.release.set()

    def crash(point: str) -> None:
        if point == "after_compute":
            raise RuntimeError("simulated crash")

    selected = settings(tmp_path)
    with api_client(selected, crash_hook=crash) as first_client:
        create_submission(first_client, "submission-1")
        job = request_analysis(first_client, "submission-1", "key-1")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            body = first_client.get(
                f"/jobs/{job['job_id']}", headers=STUDENT
            ).json()
            if body["status"] == "running":
                break
            time.sleep(0.02)
        assert body["status"] == "running"
        assert body["report_id"] is None

    restarted = settings(tmp_path, create_schema=False)
    with api_client(restarted) as second_client:
        recovered = wait_for_terminal(second_client, job["job_id"])
        assert recovered["status"] == "succeeded"
        reports = second_client.get(
            "/submissions/submission-1/reports", headers=STUDENT
        ).json()
        assert len(reports) == 1
