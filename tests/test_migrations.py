from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parents[1]


def test_alembic_upgrade_creates_persistence_schema(
    tmp_path: Path, monkeypatch
) -> None:
    database_url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")

    engine = create_engine(database_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {
        "assignments",
        "submissions",
        "analysis_jobs",
        "analysis_reports",
        "teacher_decisions",
    } <= tables
    job_columns = {column["name"] for column in inspector.get_columns("analysis_jobs")}
    assert {
        "job_id",
        "submission_hash",
        "analyzer_id",
        "analyzer_version",
        "config_hash",
        "status",
        "attempt_no",
        "correlation_id",
    } <= job_columns
    indexes = {index["name"] for index in inspector.get_indexes("analysis_reports")}
    assert "uq_reports_canonical_job" in indexes
    decision_columns = {
        column["name"] for column in inspector.get_columns("teacher_decisions")
    }
    assert {
        "decision_id",
        "report_id",
        "teacher_id",
        "outcome",
        "rationale",
        "created_at",
    } <= decision_columns
    decision_indexes = {
        index["name"] for index in inspector.get_indexes("teacher_decisions")
    }
    assert {
        "ix_teacher_decisions_report_id",
        "ix_teacher_decisions_teacher_id",
    } <= decision_indexes
    engine.dispose()
