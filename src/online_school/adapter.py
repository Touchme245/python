
from online_school.domain import Submission
from online_school.service import IntakeResult, SubmissionIntakeService


def submit_json(service: SubmissionIntakeService, raw_json: str) -> tuple[str, Submission]:
    result: IntakeResult = service.accept_json(raw_json)
    return result.status, result.submission
