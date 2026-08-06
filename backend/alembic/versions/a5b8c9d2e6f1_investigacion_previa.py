"""investigación previa: rol Investigador y fase aprobable (ADR 0020)

Revision ID: a5b8c9d2e6f1
Revises: f3c7d8e1a2b4
Create Date: 2026-07-23 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# Identificadores de revisión, usados por Alembic.
revision: str = "a5b8c9d2e6f1"
down_revision: str | None = "f3c7d8e1a2b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # La tarea lleva investigación previa: el pipeline inserta la fase de
    # investigación (ADR 0020). Nullable: una ejecución anterior se lee sin
    # fricción (se interpreta False), igual que `visual` (ADR 0019).
    op.add_column("executions", sa.Column("research", sa.Boolean(), nullable=True))
    # La fase de investigación con sus rondas (cada una con su informe
    # estructurado), en JSONB con la misma forma que el fichero JSON (ADR 0012).
    # Nullable: una tarea sin investigación —y todo registro anterior— no la
    # tiene, y se lee como `research=None`.
    op.add_column(
        "pipeline_runs",
        sa.Column("research", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pipeline_runs", "research")
    op.drop_column("executions", "research")
