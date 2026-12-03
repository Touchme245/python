from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .models import SubmissionRecord


def read_jsonl(path: str | Path) -> Iterator[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"JSONL line {line_number}: {exc.msg}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"JSONL line {line_number}: expected object")
            yield item


def validate_record(item: dict[str, Any]) -> SubmissionRecord:
    required_text_fields = ("submission_id", "student_id", "assignment_id", "family_id")
    for key in required_text_fields:
        value = item.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Missing or invalid field: {key}")
    code = item.get("code")
    if not isinstance(code, str):
        raise ValueError("Missing or invalid field: code")
    version = item.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("version must be a positive integer")
    templates = item.get("template_lines", [])
    if not isinstance(templates, list) or any(not isinstance(value, str) for value in templates):
        raise ValueError("template_lines must be a list of strings")
    return SubmissionRecord(
        submission_id=item["submission_id"],
        student_id=item["student_id"],
        assignment_id=item["assignment_id"],
        code=code,
        family_id=item["family_id"],
        version=version,
        template_lines=tuple(templates),
    )


def read_validate(path: str | Path) -> Iterator[SubmissionRecord]:
    for item in read_jsonl(path):
        yield validate_record(item)
