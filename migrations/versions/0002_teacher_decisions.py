"""teacher decisions

Revision ID: 0002_teacher_decisions
Revises: 0001_initial
Create Date: 2026-12-04 10:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_teacher_decisions"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "teacher_decisions",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("teacher_id", sa.String(length=128), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('no_issue', 'needs_clarification', 'policy_violation')",
            name="ck_teacher_decisions_outcome",
        ),
        sa.ForeignKeyConstraint(["report_id"], ["analysis_reports.report_id"]),
        sa.PrimaryKeyConstraint("decision_id"),
    )
    op.create_index(
        "ix_teacher_decisions_report_id",
        "teacher_decisions",
        ["report_id"],
    )
    op.create_index(
        "ix_teacher_decisions_teacher_id",
        "teacher_decisions",
        ["teacher_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_teacher_decisions_teacher_id", table_name="teacher_decisions")
    op.drop_index("ix_teacher_decisions_report_id", table_name="teacher_decisions")
    op.drop_table("teacher_decisions")
