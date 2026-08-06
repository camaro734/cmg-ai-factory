"""Modelos ORM. **Detalle de infraestructura, no dominio** (ADR 0001, 0012).

Cada tabla mapea uno de los almacenes que hoy viven en JSON bajo `state/`. Los
nombres de columna reproducen las claves del JSON correspondiente para que la
equivalencia sea evidente y la migración de datos, mecánica.

Diferencias deliberadas frente al JSON, explicadas en ADR 0012:

- **No hay columna `managed_by`.** En los ficheros, esa marca distinguía un
  registro de la fábrica de uno ajeno que cayera en el mismo directorio. Aquí la
  frontera es la propia tabla: todo lo que hay dentro es nuestro.
- **`record_version`** se conserva: permite evolucionar el formato de las
  columnas JSONB (`steps`, `output`, `changes`, `last_test`) sin una migración
  de esquema.
- Las estructuras anidadas (fases de un plan, salida y cambios de un agente, la
  última prueba de un proveedor) van en columnas **JSONB**, con exactamente la
  misma forma que tenían en el fichero. No se normalizan en tablas aparte: son
  datos que solo se leen junto con su registro y nunca se consultan por dentro.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base

RECORD_VERSION = 1


def _timestamptz() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False)


class ExecutionModel(Base):
    """Espejo de `state/executions/*.json` (Execution Engine, ADR 0008)."""

    __tablename__ = "executions"

    execution_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    work_request_id: Mapped[str] = mapped_column(Text, nullable=False)
    project_key: Mapped[str] = mapped_column(String(64), nullable=False)
    agent: Mapped[str] = mapped_column(String(64), nullable=False)
    risk: Mapped[str] = mapped_column(String(32), nullable=False)
    requires_human_approval: Mapped[bool] = mapped_column(Boolean, nullable=False)
    steps: Mapped[Any] = mapped_column(JSONB, nullable=False)
    step_count: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    description_digest: Mapped[str] = mapped_column(Text, nullable=False)
    branch: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str | None] = mapped_column(Text)
    unblocked: Mapped[bool | None] = mapped_column(Boolean)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[str | None] = mapped_column(Text)
    workspace_id: Mapped[str | None] = mapped_column(String(255))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # La tarea es visual (ADR 0019): el pipeline inserta la fase de diseño.
    # Nullable para leer sin fricción registros anteriores (se lee como False).
    visual: Mapped[bool | None] = mapped_column(Boolean)
    # La tarea lleva investigación previa (ADR 0020). Mismo criterio que `visual`.
    research: Mapped[bool | None] = mapped_column(Boolean)
    auto_publish: Mapped[bool | None] = mapped_column(Boolean)
    record_version: Mapped[int] = mapped_column(Integer, nullable=False, default=RECORD_VERSION)


class AgentRunModel(Base):
    """Espejo de `state/agent_runs/*.json` (Claude Code Adapter, ADR 0010)."""

    __tablename__ = "agent_runs"

    agent_run_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    agent_run_request_id: Mapped[str] = mapped_column(Text, nullable=False)
    # `execution_id` es un dato del dominio, no una clave foránea impuesta: los
    # almacenes son independientes (se pueden importar por separado) y la
    # entidad lo trata como texto. No se declara FK a propósito.
    execution_id: Mapped[str] = mapped_column(String(255), nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(255), nullable=False)
    project_key: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_digest: Mapped[str] = mapped_column(Text, nullable=False)
    plan_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_chars: Mapped[int] = mapped_column(Integer, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_code: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    output: Mapped[Any] = mapped_column(JSONB, nullable=False)
    changes: Mapped[Any | None] = mapped_column(JSONB)
    warnings: Mapped[Any] = mapped_column(JSONB, nullable=False)
    record_version: Mapped[int] = mapped_column(Integer, nullable=False, default=RECORD_VERSION)


class WorkspaceModel(Base):
    """Espejo de `state/workspaces/*.json` (Workspace Manager, ADR 0007)."""

    __tablename__ = "workspaces"

    workspace_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    project_key: Mapped[str] = mapped_column(String(64), nullable=False)
    branch: Mapped[str] = mapped_column(Text, nullable=False)
    base_branch: Mapped[str] = mapped_column(Text, nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(Text, nullable=False)
    record_version: Mapped[int] = mapped_column(Integer, nullable=False, default=RECORD_VERSION)


class PipelineRunModel(Base):
    """Espejo de `state/pipelines/*.json` (Pipeline del ciclo de vida, ADR 0014).

    Uno por ejecución: `execution_id` es la clave primaria. Las estructuras
    anidadas (fases, hallazgos de seguridad, verificaciones, cambios, informe y
    Pull Request) van en columnas JSONB con la misma forma que el fichero, por el
    mismo criterio que el resto de modelos: son datos que solo se leen junto con
    su registro y nunca se consultan por dentro.
    """

    __tablename__ = "pipeline_runs"

    # `execution_id` es un dato del dominio (patrón `exec--…`), no una clave
    # foránea impuesta: los almacenes son independientes. No se declara FK.
    execution_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    project_key: Mapped[str] = mapped_column(String(64), nullable=False)
    branch: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    developer_agent_run_id: Mapped[str | None] = mapped_column(String(255))
    phases: Mapped[Any] = mapped_column(JSONB, nullable=False)
    security: Mapped[Any | None] = mapped_column(JSONB)
    verifications: Mapped[Any] = mapped_column(JSONB, nullable=False)
    changes: Mapped[Any | None] = mapped_column(JSONB)
    report: Mapped[Any | None] = mapped_column(JSONB)
    pull_request: Mapped[Any | None] = mapped_column(JSONB)
    warnings: Mapped[Any] = mapped_column(JSONB, nullable=False)
    # Bucle de corrección automática (ADR 0015): rondas, en qué ronda se resolvió
    # y coste acumulado. Nullable para leer sin fricción registros del ADR 0014.
    repairs: Mapped[Any | None] = mapped_column(JSONB)
    resolved_attempt: Mapped[int | None] = mapped_column(Integer)
    budget_usd: Mapped[float | None] = mapped_column(Float)
    # Fase de diseño de una tarea visual (ADR 0019): sus rondas y la ronda
    # aprobada. Nullable: una tarea no visual —y todo registro anterior— no la tiene.
    design: Mapped[Any | None] = mapped_column(JSONB)
    # Fase de investigación previa (ADR 0020): sus rondas (cada una con su
    # informe estructurado) y la ronda aprobada. Mismo criterio que `design`.
    research: Mapped[Any | None] = mapped_column(JSONB)
    record_version: Mapped[int] = mapped_column(Integer, nullable=False, default=RECORD_VERSION)


class AIProviderSettingsModel(Base):
    """Espejo de `state/ai_providers/*.json` (Proveedores de IA).

    Nunca la credencial: eso vive cifrado en `CredentialVault`, igual que en el
    adaptador JSON. `has_credential`/`credential_updated_at` no se guardan aquí.
    """

    __tablename__ = "ai_provider_settings"

    provider_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str | None] = mapped_column(Text)
    default_model: Mapped[str | None] = mapped_column(Text)
    default_voice_id: Mapped[str | None] = mapped_column(Text)
    default_voice_model: Mapped[str | None] = mapped_column(Text)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False)
    last_test: Mapped[Any | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[str] = mapped_column(Text, nullable=False)
    record_version: Mapped[int] = mapped_column(Integer, nullable=False, default=RECORD_VERSION)


class AIProviderAuditEntryModel(Base):
    """Espejo de `state/ai_provider_audit/*.jsonl` (auditoría de proveedores).

    El JSONL no tiene identificador por línea; aquí se añade un `id` sustituto
    autoincremental. El vocabulario de `action`/`outcome` sigue siendo cerrado en
    el dominio (`AIProviderAuditAction`), no en la base de datos.
    """

    __tablename__ = "ai_provider_audit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    provider_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)


class GovernanceAuditEntryModel(Base):
    """Espejo de `state/governance_audit/governance.jsonl` (gobernanza, ADR 0016).

    Registra la resolución de planes bloqueados. Vocabulario cerrado en el dominio
    (`GovernanceAction`), no en la base de datos. Nunca la petición cruda ni un
    secreto: solo un digest de la descripción y datos seguros de mostrar.
    """

    __tablename__ = "governance_audit"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    actor: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    description_digest: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    classification_rule: Mapped[str] = mapped_column(Text, nullable=False)
    block_category: Mapped[str | None] = mapped_column(String(32))
    options_offered: Mapped[Any] = mapped_column(JSONB, nullable=False)
    chosen_option: Mapped[str | None] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(Text, nullable=False)


class DeployRunModel(Base):
    """Espejo de `state/deploys/*.json` (autodespliegue, ADR 0017).

    Uno por despliegue: `deploy_id` es la clave primaria. Fases y log en JSONB.
    Nunca la salida cruda de un proceso ni un secreto: el log ya viene redactado.
    """

    __tablename__ = "deploy_runs"

    deploy_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    triggered_by: Mapped[str] = mapped_column(Text, nullable=False)
    execution_id: Mapped[str | None] = mapped_column(String(255), index=True)
    from_commit: Mapped[str | None] = mapped_column(String(64))
    to_commit: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    rolled_back: Mapped[bool] = mapped_column(Boolean, nullable=False)
    log: Mapped[Any] = mapped_column(JSONB, nullable=False)
    phases: Mapped[Any] = mapped_column(JSONB, nullable=False)
