"""diseño del pipeline y tarea visual (ADR 0019)

Revision ID: f3c7d8e1a2b4
Revises: e1f4a7b9c2d3
Create Date: 2026-07-22 15:30:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# Identificadores de revisión, usados por Alembic.
revision: str = "f3c7d8e1a2b4"
down_revision: str | None = "e1f4a7b9c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # La tarea es visual: el pipeline inserta la fase de diseño (ADR 0019).
    # Nullable: una ejecución anterior se lee sin fricción (se interpreta False).
    op.add_column("executions", sa.Column("visual", sa.Boolean(), nullable=True))
    # La fase de diseño con sus rondas, en JSONB con la misma forma que el fichero
    # JSON (ADR 0012). Nullable: una tarea no visual —y todo registro anterior— no
    # la tiene, y se lee como `design=None`.
    op.add_column(
        "pipeline_runs",
        sa.Column("design", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pipeline_runs", "design")
    op.drop_column("executions", "visual")
