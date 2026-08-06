"""publicación automática por tarea (ADR 0022)

Revision ID: b7c2d4e8f1a3
Revises: a5b8c9d2e6f1
Create Date: 2026-08-06 16:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# Identificadores de revisión, usados por Alembic.
revision: str = "b7c2d4e8f1a3"
down_revision: str | None = "a5b8c9d2e6f1"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    # Nullable a propósito (aditiva y compatible hacia atrás, como manda
    # SELF_DEPLOY_SETUP.md): los registros anteriores se leen como False.
    op.add_column("executions", sa.Column("auto_publish", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("executions", "auto_publish")
