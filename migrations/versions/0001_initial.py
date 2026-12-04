"""initial persistence schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-03 21:45:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "assignments",
        sa.Column("assignment_id", sa.String(length=128), nullable=False),
        sa.Column("teacher_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("requirements", sa.JSON(), nullable=False),
        sa.Column("allowed_templates", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("assignment_id"),
    )
    op.create_index("ix_assignments_teacher_id", "assignments", ["teacher_id"])

    op.create_table(
        "submissions",
        sa.Column("submission_id", sa.String(length=128), nullable=False),
        sa.Column("student_id", sa.String(length=128), nullable=False),
        sa.Column("assignment_id", sa.String(length=128), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("ai_declaration", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["assignments.assignment_id"]),
        sa.PrimaryKeyConstraint("submission_id"),
    )
    op.create_index("ix_submissions_student_id", "submissions", ["student_id"])
    op.create_index("ix_submissions_assignment_id", "submissions", ["assignment_id"])
    op.create_index("ix_submissions_content_hash", "submissions", ["content_hash"])

    op.create_table(
        "analysis_jobs",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=128), nullable=False),
        sa.Column("submission_hash", sa.String(length=64), nullable=False),
        sa.Column("analyzer_id", sa.String(length=128), nullable=False),
        sa.Column("analyzer_version", sa.String(length=64), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("principal_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.submission_id"]),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint(
            "principal_id",
            "idempotency_key",
            name="uq_jobs_principal_idempotency",
        ),
    )
    op.create_index("ix_analysis_jobs_submission_id", "analysis_jobs", ["submission_id"])
    op.create_index("ix_analysis_jobs_status", "analysis_jobs", ["status"])
    op.create_index("ix_analysis_jobs_principal_id", "analysis_jobs", ["principal_id"])
    op.create_index("ix_analysis_jobs_correlation_id", "analysis_jobs", ["correlation_id"])

    op.create_table(
        "analysis_reports",
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=128), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("canonical", sa.Boolean(), nullable=False),
        sa.Column("analyzer_id", sa.String(length=128), nullable=False),
        sa.Column("analyzer_version", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["analysis_jobs.job_id"]),
        sa.ForeignKeyConstraint(["submission_id"], ["submissions.submission_id"]),
        sa.PrimaryKeyConstraint("report_id"),
        sa.UniqueConstraint("job_id", "attempt_no", name="uq_reports_job_attempt"),
    )
    op.create_index("ix_analysis_reports_job_id", "analysis_reports", ["job_id"])
    op.create_index("ix_analysis_reports_submission_id", "analysis_reports", ["submission_id"])
    op.create_index(
        "uq_reports_canonical_job",
        "analysis_reports",
        ["job_id"],
        unique=True,
        sqlite_where=sa.text("canonical = 1"),
        postgresql_where=sa.text("canonical"),
    )


def downgrade() -> None:
    op.drop_index("uq_reports_canonical_job", table_name="analysis_reports")
    op.drop_index("ix_analysis_reports_submission_id", table_name="analysis_reports")
    op.drop_index("ix_analysis_reports_job_id", table_name="analysis_reports")
    op.drop_table("analysis_reports")
    op.drop_index("ix_analysis_jobs_correlation_id", table_name="analysis_jobs")
    op.drop_index("ix_analysis_jobs_principal_id", table_name="analysis_jobs")
    op.drop_index("ix_analysis_jobs_status", table_name="analysis_jobs")
    op.drop_index("ix_analysis_jobs_submission_id", table_name="analysis_jobs")
    op.drop_table("analysis_jobs")
    op.drop_index("ix_submissions_content_hash", table_name="submissions")
    op.drop_index("ix_submissions_assignment_id", table_name="submissions")
    op.drop_index("ix_submissions_student_id", table_name="submissions")
    op.drop_table("submissions")
    op.drop_index("ix_assignments_teacher_id", table_name="assignments")
    op.drop_table("assignments")
