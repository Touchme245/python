import json

import pytest

from online_school.errors import InvalidSubmission, SubmissionConflict
from online_school.repository import InMemorySubmissionRepository
from online_school.service import SubmissionIntakeService

BASE = {
    "submission_id": "sub-1",
    "student_id": "student-1",
    "assignment_id": "lab-1",
    "submitted_at": "2026-10-12T12:30:00+03:00",
    "text": "my answer",
    "code": "print('hello')",
    "ai_declaration": False,
}


@pytest.fixture
def setup_service():
    repository = InMemorySubmissionRepository()
    return repository, SubmissionIntakeService(repository)


def encoded(data):
    return json.dumps(data, ensure_ascii=False)


def test_accepts_valid_submission(setup_service):
    repository, service = setup_service
    result = service.accept_json(encoded(BASE))
    assert result.status == "accepted"
    assert result.submission.submission_id == "sub-1"
    assert repository.count() == 1


def test_same_id_and_same_content_is_duplicate(setup_service):
    repository, service = setup_service
    first = service.accept_json(encoded(BASE))
    second = service.accept_json(encoded(BASE))
    assert first.status == "accepted"
    assert second.status == "duplicate"
    assert second.submission is first.submission
    assert repository.count() == 1


def test_same_id_different_content_is_conflict_and_does_not_overwrite(setup_service):
    repository, service = setup_service
    first = service.accept_json(encoded(BASE))
    changed = {**BASE, "code": "print('different')"}
    with pytest.raises(SubmissionConflict) as exc:
        service.accept_json(encoded(changed))
    assert exc.value.error.code == "SUBMISSION_CONFLICT"
    assert repository.get("sub-1") is first.submission
    assert repository.count() == 1


@pytest.mark.parametrize(
    ("change", "expected_code", "expected_field"),
    [
        ({"student_id": "  "}, "INVALID_FIELD", "student_id"),
        ({"submitted_at": "yesterday"}, "INVALID_TIMESTAMP", "submitted_at"),
        ({"submitted_at": "2026-10-12T12:30:00"}, "INVALID_TIMESTAMP", "submitted_at"),
        ({"unexpected": "value"}, "UNKNOWN_FIELD", "unexpected"),
        ({"student_id": None}, "INVALID_FIELD", "student_id"),
    ],
)
def test_invalid_fields(setup_service, change, expected_code, expected_field):
    _, service = setup_service
    with pytest.raises(InvalidSubmission) as exc:
        service.accept_json(encoded({**BASE, **change}))
    assert exc.value.error.code == expected_code
    assert exc.value.error.field == expected_field


def test_missing_required_field(setup_service):
    _, service = setup_service
    data = dict(BASE)
    del data["student_id"]
    with pytest.raises(InvalidSubmission) as exc:
        service.accept_json(encoded(data))
    assert exc.value.error.code == "MISSING_FIELD"
    assert exc.value.error.field == "student_id"


def test_invalid_json_is_reported(setup_service):
    _, service = setup_service
    with pytest.raises(InvalidSubmission) as exc:
        service.accept_json('{"submission_id":')
    assert exc.value.error.code in {"INVALID_JSON", "SCHEMA_VIOLATION"}


def test_input_dictionary_is_not_mutated(setup_service):
    _, service = setup_service
    original = dict(BASE)
    snapshot = dict(original)
    service.accept_input(__import__("online_school.schemas", fromlist=["SubmissionInput"]).SubmissionInput.model_validate(original))
    assert original == snapshot
