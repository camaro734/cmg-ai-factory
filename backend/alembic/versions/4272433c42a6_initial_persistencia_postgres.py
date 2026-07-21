"""initial persistencia postgres

Revision ID: 4272433c42a6
Revises:
Create Date: 2026-07-21 03:36:43.979430

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# Identificadores de revisión, usados por Alembic.
revision: str = "4272433c42a6"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Migración inicial (ADR 0012). Crea las cinco tablas que reflejan los
    # almacenes JSON de `state/`. Autogenerada con `--autogenerate` y revisada:
    # tipos, nullabilidad y JSONB coinciden con los modelos de
    # `app/infrastructure/db/models.py`.
    op.create_table(
        "agent_runs",
        sa.Column("agent_run_id", sa.String(length=255), nullable=False),
        sa.Column("agent_run_request_id", sa.Text(), nullable=False),
        sa.Column("execution_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=255), nullable=False),
        sa.Column("project_key", sa.String(length=64), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column("prompt_digest", sa.Text(), nullable=False),
        sa.Column("plan_fingerprint", sa.Text(), nullable=False),
        sa.Column("prompt_chars", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("record_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("agent_run_id", name=op.f("pk_agent_runs")),
    )
    op.create_table(
        "ai_provider_audit",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_provider_audit")),
    )
    op.create_index(
        op.f("ix_ai_provider_audit_occurred_at"), "ai_provider_audit", ["occurred_at"], unique=False
    )
    op.create_index(
        op.f("ix_ai_provider_audit_provider_id"), "ai_provider_audit", ["provider_id"], unique=False
    )
    op.create_table(
        "ai_provider_settings",
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=True),
        sa.Column("default_model", sa.Text(), nullable=True),
        sa.Column("default_voice_id", sa.Text(), nullable=True),
        sa.Column("default_voice_model", sa.Text(), nullable=True),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("last_test", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.Column("record_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("provider_id", name=op.f("pk_ai_provider_settings")),
    )
    op.create_table(
        "executions",
        sa.Column("execution_id", sa.String(length=255), nullable=False),
        sa.Column("work_request_id", sa.Text(), nullable=False),
        sa.Column("project_key", sa.String(length=64), nullable=False),
        sa.Column("agent", sa.String(length=64), nullable=False),
        sa.Column("risk", sa.String(length=32), nullable=False),
        sa.Column("requires_human_approval", sa.Boolean(), nullable=False),
        sa.Column("steps", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("step_count", sa.Integer(), nullable=False),
        sa.Column("plan_fingerprint", sa.Text(), nullable=False),
        sa.Column("description_digest", sa.Text(), nullable=False),
        sa.Column("branch", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.Text(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.Text(), nullable=True),
        sa.Column("workspace_id", sa.String(length=255), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("record_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("execution_id", name=op.f("pk_executions")),
    )
    op.create_table(
        "workspaces",
        sa.Column("workspace_id", sa.String(length=255), nullable=False),
        sa.Column("project_key", sa.String(length=64), nullable=False),
        sa.Column("branch", sa.Text(), nullable=False),
        sa.Column("base_branch", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("record_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("workspace_id", name=op.f("pk_workspaces")),
    )
    # ### end Alembic commands ###


def downgrade() -> None:
    # Elimina las cinco tablas en orden inverso. Destruye los datos migrados: solo
    # para revertir la adopción de Postgres, con un respaldo hecho antes.
    op.drop_table("workspaces")
    op.drop_table("executions")
    op.drop_table("ai_provider_settings")
    op.drop_index(op.f("ix_ai_provider_audit_provider_id"), table_name="ai_provider_audit")
    op.drop_index(op.f("ix_ai_provider_audit_occurred_at"), table_name="ai_provider_audit")
    op.drop_table("ai_provider_audit")
    op.drop_table("agent_runs")
    # ### end Alembic commands ###
