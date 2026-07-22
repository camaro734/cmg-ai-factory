"""deploy runs — autodespliegue (ADR 0017)

Revision ID: e1f4a7b9c2d3
Revises: d9a3b1c2e4f7
Create Date: 2026-07-22 04:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e1f4a7b9c2d3"
down_revision: str | None = "d9a3b1c2e4f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deploy_runs",
        sa.Column("deploy_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("triggered_by", sa.Text(), nullable=False),
        sa.Column("execution_id", sa.String(length=255), nullable=True),
        sa.Column("from_commit", sa.String(length=64), nullable=True),
        sa.Column("to_commit", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("rolled_back", sa.Boolean(), nullable=False),
        sa.Column("log", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("phases", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("deploy_id", name=op.f("pk_deploy_runs")),
    )
    op.create_index(op.f("ix_deploy_runs_execution_id"), "deploy_runs", ["execution_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_deploy_runs_execution_id"), table_name="deploy_runs")
    op.drop_table("deploy_runs")
