"""pipeline runs (ADR 0014)

Revision ID: b7e1a2c3d4e5
Revises: 4272433c42a6
Create Date: 2026-07-21 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# Identificadores de revisión, usados por Alembic.
revision: str = "b7e1a2c3d4e5"
down_revision: str | None = "4272433c42a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Tabla del pipeline del ciclo de vida completo (ADR 0014). Refleja el
    # almacén JSON `state/pipelines/`. Uno por ejecución: `execution_id` es la
    # clave primaria. Las estructuras anidadas van en columnas JSONB, con la
    # misma forma que el fichero, igual que el resto de tablas (ADR 0012).
    op.create_table(
        "pipeline_runs",
        sa.Column("execution_id", sa.String(length=255), nullable=False),
        sa.Column("project_key", sa.String(length=64), nullable=False),
        sa.Column("branch", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("developer_agent_run_id", sa.String(length=255), nullable=True),
        sa.Column("phases", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("security", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("verifications", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("pull_request", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("record_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("execution_id", name=op.f("pk_pipeline_runs")),
    )


def downgrade() -> None:
    op.drop_table("pipeline_runs")
