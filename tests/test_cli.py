import json

from online_school.cli import import_jsonl


def test_jsonl_import_continues_after_bad_line(tmp_path):
    good = {
        "submission_id": "sub-1",
        "student_id": "student-1",
        "assignment_id": "lab-1",
        "submitted_at": "2026-10-12T12:30:00+03:00",
        "text": "answer",
        "code": "print(1)",
        "ai_declaration": False,
    }
    path = tmp_path / "submissions.jsonl"
    path.write_text(
        json.dumps(good) + "\n" +
        '{"submission_id":\n' +
        json.dumps(good) + "\n",
        encoding="utf-8",
    )
    report = import_jsonl(path)
    assert len(report["accepted"]) == 1
    assert len(report["errors"]) == 1
    assert report["errors"][0]["line"] == 2
    assert len(report["duplicate"]) == 1
