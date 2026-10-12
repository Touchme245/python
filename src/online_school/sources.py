from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import TextIO

from online_school.domain import Submission
from online_school.schemas import SubmissionInput


class InMemorySubmissionSource:
    def __init__(self, submissions: Iterable[Submission]) -> None:
        self._submissions = tuple(submissions)
        self._entered = False

    def __enter__(self) -> InMemorySubmissionSource:
        if self._entered:
            raise RuntimeError("Источник уже открыт")
        self._entered = True
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self._entered = False
        return False

    def iter_submissions(self) -> Iterator[Submission]:
        if not self._entered:
            raise RuntimeError("Источник нужно использовать внутри with")
        yield from self._submissions


class JsonlSubmissionSource:

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._file: TextIO | None = None

    def __enter__(self) -> JsonlSubmissionSource:
        if self._file is not None:
            raise RuntimeError("Источник уже открыт")
        self._file = self.path.open("r", encoding="utf-8")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        if self._file is not None:
            self._file.close()
            self._file = None
        return False

    def iter_submissions(self) -> Iterator[Submission]:
        if self._file is None:
            raise RuntimeError("Источник нужно использовать внутри with")
        for line_number, line in enumerate(self._file, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("JSONL-запись должна быть объектом")
                content_hash = row.pop("content_hash", "")
                payload = SubmissionInput.model_validate(row)
                if not isinstance(content_hash, str):
                    raise ValueError("content_hash должен быть строкой")
                yield Submission(
                    submission_id=payload.submission_id,
                    student_id=payload.student_id,
                    assignment_id=payload.assignment_id,
                    submitted_at=payload.submitted_at,
                    text=payload.text,
                    code=payload.code,
                    ai_declaration=payload.ai_declaration,
                    content_hash=content_hash,
                )
            except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Некорректная запись источника в строке {line_number}: {exc}") from exc
