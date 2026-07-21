"""governance audit + executions.unblocked (ADR 0016)

Revision ID: d9a3b1c2e4f7
Revises: c8f2d3e4a5b6
Create Date: 2026-07-21 19:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d9a3b1c2e4f7"
down_revision: str | None = "c8f2d3e4a5b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Auditoría de gobernanza (ADR 0016). Espejo de state/governance_audit.
    op.create_table(
        "governance_audit",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("description_digest", sa.String(length=64), nullable=False),
        sa.Column("classification_rule", sa.Text(), nullable=False),
        sa.Column("block_category", sa.String(length=32), nullable=True),
        sa.Column("options_offered", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("chosen_option", sa.String(length=32), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_governance_audit")),
    )
    op.create_index(op.f("ix_governance_audit_occurred_at"), "governance_audit", ["occurred_at"])
    op.create_index(
        op.f("ix_governance_audit_description_digest"),
        "governance_audit",
        ["description_digest"],
    )

    # Marca de desbloqueo por administrador en la ejecución (ADR 0016). Nullable:
    # una ejecución del ADR 0008 se lee como no desbloqueada.
    op.add_column("executions", sa.Column("unblocked", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("executions", "unblocked")
    op.drop_index(op.f("ix_governance_audit_description_digest"), table_name="governance_audit")
    op.drop_index(op.f("ix_governance_audit_occurred_at"), table_name="governance_audit")
    op.drop_table("governance_audit")
