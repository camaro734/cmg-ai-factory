"""pipeline repairs — bucle de corrección automática (ADR 0015)

Revision ID: c8f2d3e4a5b6
Revises: b7e1a2c3d4e5
Create Date: 2026-07-21 16:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# Identificadores de revisión, usados por Alembic.
revision: str = "c8f2d3e4a5b6"
down_revision: str | None = "b7e1a2c3d4e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Tres columnas nuevas para el bucle de corrección (ADR 0015). Todas
    # nullable: un `pipeline_runs` del ADR 0014 se lee sin fricción
    # (`repairs=()`, `resolved_attempt=None`, `budget_usd=0.0`). Las rondas van
    # en JSONB, con la misma forma que el fichero JSON, igual que el resto de
    # estructuras anidadas de la tabla (ADR 0012).
    op.add_column(
        "pipeline_runs",
        sa.Column("repairs", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("pipeline_runs", sa.Column("resolved_attempt", sa.Integer(), nullable=True))
    op.add_column("pipeline_runs", sa.Column("budget_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("pipeline_runs", "budget_usd")
    op.drop_column("pipeline_runs", "resolved_attempt")
    op.drop_column("pipeline_runs", "repairs")
