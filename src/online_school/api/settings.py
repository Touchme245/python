from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ASSIGNMENTS_FILE = REPOSITORY_ROOT / "data" / "assignments.json"

DEFAULT_TOKENS: dict[str, dict[str, str]] = {
    "student-token-alice": {"role": "student", "id": "alice"},
    "student-token-bob": {"role": "student", "id": "bob"},
    "teacher-token-1": {"role": "teacher", "id": "teacher-1"},
    "teacher-token-2": {"role": "teacher", "id": "teacher-2"},
}


@dataclass(frozen=True, slots=True)
class Principal:
    role: str
    principal_id: str

    def __post_init__(self) -> None:
        if self.role not in {"student", "teacher"}:
            raise ValueError("role должен быть student или teacher")
        if not self.principal_id.strip():
            raise ValueError("principal_id не должен быть пустым")

    @property
    def storage_id(self) -> str:
        return f"{self.role}:{self.principal_id}"


def _parse_tokens(payload: Any) -> dict[str, Principal]:
    if not isinstance(payload, dict):
        raise ValueError("AUTH_TOKENS_JSON должен быть объектом token -> principal")
    tokens: dict[str, Principal] = {}
    for token, value in payload.items():
        if not isinstance(token, str) or not token:
            raise ValueError("Токен должен быть непустой строкой")
        if not isinstance(value, dict):
            raise ValueError("Описание principal должно быть объектом")
        role = value.get("role")
        principal_id = value.get("id")
        if not isinstance(role, str) or not isinstance(principal_id, str):
            raise ValueError("Principal должен содержать строковые role и id")
        tokens[token] = Principal(role, principal_id)
    if not tokens:
        raise ValueError("Список токенов не должен быть пустым")
    return tokens


def load_auth_tokens(
    raw_json: str | None = None, path: str | Path | None = None
) -> dict[str, Principal]:
    if raw_json:
        return _parse_tokens(json.loads(raw_json))
    if path:
        return _parse_tokens(json.loads(Path(path).read_text(encoding="utf-8")))
    return _parse_tokens(DEFAULT_TOKENS)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class ApiSettings:
    database_url: str = "sqlite:///./online_school.db"
    auth_tokens: Mapping[str, Principal] = field(
        default_factory=lambda: load_auth_tokens()
    )
    assignments_file: Path = DEFAULT_ASSIGNMENTS_FILE
    concurrency_limit: int = 3
    queue_limit: int = 10
    job_timeout_seconds: float = 30.0
    max_attempts: int = 3
    retry_base_seconds: float = 0.25
    retry_jitter_seconds: float = 0.0
    create_schema: bool = False
    seed_demo: bool = True
    allowed_analyzers: tuple[str, ...] = ("length", "template", "ai-declaration")
    default_analyzer: str = "length"
    log_level: str = "INFO"
    log_format: str = "text"

    def __post_init__(self) -> None:
        if self.concurrency_limit < 1:
            raise ValueError("concurrency_limit должен быть положительным")
        if self.queue_limit < 1:
            raise ValueError("queue_limit должен быть положительным")
        if self.job_timeout_seconds <= 0:
            raise ValueError("job_timeout_seconds должен быть положительным")
        if self.max_attempts < 1:
            raise ValueError("max_attempts должен быть положительным")
        if self.retry_base_seconds < 0:
            raise ValueError("retry_base_seconds не должен быть отрицательным")
        if self.retry_jitter_seconds < 0:
            raise ValueError("retry_jitter_seconds не должен быть отрицательным")
        if self.default_analyzer not in self.allowed_analyzers:
            raise ValueError("default_analyzer должен входить в allowed_analyzers")
        if self.log_format not in {"text", "json"}:
            raise ValueError("log_format должен быть text или json")

    @classmethod
    def from_env(cls) -> ApiSettings:
        tokens = load_auth_tokens(
            raw_json=os.getenv("AUTH_TOKENS_JSON"),
            path=os.getenv("AUTH_TOKENS_FILE"),
        )
        return cls(
            database_url=os.getenv("DATABASE_URL", "sqlite:///./online_school.db"),
            auth_tokens=tokens,
            assignments_file=Path(
                os.getenv("ASSIGNMENTS_FILE", str(DEFAULT_ASSIGNMENTS_FILE))
            ),
            concurrency_limit=int(os.getenv("CONCURRENCY_LIMIT", "3")),
            queue_limit=int(os.getenv("QUEUE_LIMIT", "10")),
            job_timeout_seconds=float(os.getenv("JOB_TIMEOUT_SECONDS", "30")),
            max_attempts=int(os.getenv("MAX_ATTEMPTS", "3")),
            retry_base_seconds=float(os.getenv("RETRY_BASE_SECONDS", "0.25")),
            retry_jitter_seconds=float(os.getenv("RETRY_JITTER_SECONDS", "0")),
            create_schema=_env_bool("CREATE_SCHEMA", False),
            seed_demo=_env_bool("SEED_DEMO", True),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            log_format=os.getenv("LOG_FORMAT", "text"),
        )
