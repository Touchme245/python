from __future__ import annotations

import json
import logging

from online_school.logging_utils import JsonFormatter


def test_json_formatter_emits_required_fields_without_standard_noise() -> None:
    record = logging.LogRecord(
        "online_school.api",
        logging.INFO,
        __file__,
        1,
        "analysis job state changed",
        (),
        None,
    )
    record.event = "job_state"
    record.correlation_id = "correlation-1"
    record.job_id = "job-1"
    record.attempt_no = 2
    record.status = "retrying"
    record.duration_ms = 12
    record.error_code = "ANALYZER_TRANSIENT"
    record.analyzer_version = "1.0.0"

    payload = json.loads(JsonFormatter().format(record))

    assert payload["message"] == "analysis job state changed"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "online_school.api"
    assert payload["event"] == "job_state"
    assert payload["correlation_id"] == "correlation-1"
    assert payload["job_id"] == "job-1"
    assert payload["attempt_no"] == 2
    assert payload["status"] == "retrying"
    assert payload["duration_ms"] == 12
    assert payload["error_code"] == "ANALYZER_TRANSIENT"
    assert payload["analyzer_version"] == "1.0.0"
    assert "args" not in payload
    assert "msg" not in payload
    assert "pathname" not in payload
