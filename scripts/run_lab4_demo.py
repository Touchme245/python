from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient

from online_school.api.app import create_app
from online_school.api.settings import ApiSettings

STUDENT = {"Authorization": "Bearer student-token-alice"}
TEACHER = {"Authorization": "Bearer teacher-token-1"}


def wait_for_job(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = client.get(f"/jobs/{job_id}", headers=STUDENT)
        response.raise_for_status()
        body = response.json()
        if body["status"] in {"succeeded", "failed", "timed_out", "cancelled"}:
            return body
        time.sleep(0.02)
    raise RuntimeError("job did not finish")


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        settings = ApiSettings(
            database_url=f"sqlite:///{Path(directory) / 'demo.db'}",
            create_schema=True,
            concurrency_limit=1,
            queue_limit=5,
            job_timeout_seconds=5.0,
            log_level="WARNING",
        )
        with TestClient(create_app(settings)) as client:
            submission = client.post(
                "/submissions",
                headers=STUDENT,
                json={
                    "submission_id": "demo-submission",
                    "assignment_id": "lab-01",
                    "submitted_at": "2026-01-01T00:00:00+00:00",
                    "text": "Объяснение решения",
                    "code": "def solve(x):\n    return x + 1\n",
                    "ai_declaration": {
                        "used": True,
                        "declaration": "AI использован для проверки синтаксиса",
                    },
                },
            )
            submission.raise_for_status()

            analysis = client.post(
                "/submissions/demo-submission/analysis",
                headers={**STUDENT, "Idempotency-Key": "demo-analysis"},
                json={"analyzer_id": "ai-declaration"},
            )
            analysis.raise_for_status()
            job = wait_for_job(client, analysis.json()["job_id"])

            reports = client.get(
                "/submissions/demo-submission/reports", headers=STUDENT
            )
            reports.raise_for_status()
            report = reports.json()[0]

            before = client.get(
                f"/reports/{report['report_id']}/decisions", headers=STUDENT
            )
            before.raise_for_status()

            decision = client.post(
                f"/reports/{report['report_id']}/decisions",
                headers=TEACHER,
                json={
                    "outcome": "needs_clarification",
                    "rationale": "Нужно пояснить, какие фрагменты проверял AI",
                },
            )
            decision.raise_for_status()

            history = client.get(
                f"/reports/{report['report_id']}/decisions", headers=STUDENT
            )
            history.raise_for_status()

            print(
                json.dumps(
                    {
                        "submission": submission.json(),
                        "job": job,
                        "report": report,
                        "decisions_before_teacher": before.json(),
                        "teacher_decision": decision.json(),
                        "student_visible_history": history.json(),
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )


if __name__ == "__main__":
    main()
