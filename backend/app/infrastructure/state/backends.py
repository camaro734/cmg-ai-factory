"""Selección del backend de persistencia (ADR 0012).

Un único punto decide, según `AFA_DATABASE_URL`, si los cinco registros que
pueden vivir en base de datos usan los adaptadores JSON (por defecto, ADR 0003)
o los de PostgreSQL. Todo lo demás de la fábrica ignora esta decisión: los
routers dependen de puertos, no de adaptadores.

Los registros que este módulo NO cubre (command_runs, deliveries, pr_reviews)
siguen siempre en JSON: no entran en el alcance de esta fase.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.ports.agent_run_registry import AgentRunRegistry
from app.domain.ports.ai_provider_audit_log import AIProviderAuditLog
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.deploy_registry import DeployRegistry
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.governance_audit_log import GovernanceAuditLog
from app.domain.ports.pipeline_registry import PipelineRegistry
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from app.infrastructure.state.json_ai_provider_audit_log import JsonAIProviderAuditLog
from app.infrastructure.state.json_ai_provider_registry import JsonAIProviderRegistry
from app.infrastructure.state.json_deploy_registry import JsonDeployRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_governance_audit_log import JsonGovernanceAuditLog
from app.infrastructure.state.json_pipeline_registry import JsonPipelineRegistry
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry

if TYPE_CHECKING:
    # Solo para la anotación de tipo: con `from __future__ import annotations` no
    # se evalúa en tiempo de ejecución, así que un despliegue sin `AFA_DATABASE_URL`
    # nunca llega a importar SQLAlchemy.
    from sqlalchemy import Engine

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class StateBackends:
    """Los cinco registros seleccionables, más el motor si se usa base de datos.

    `engine` es `None` cuando se usan los adaptadores JSON. Cuando no lo es, la
    aplicación lo cierra al apagarse (`engine.dispose()`).
    """

    execution_registry: ExecutionRegistry
    agent_run_registry: AgentRunRegistry
    workspace_registry: WorkspaceRegistry
    pipeline_registry: PipelineRegistry
    ai_provider_registry: AIProviderRegistry
    ai_provider_audit_log: AIProviderAuditLog
    governance_audit_log: GovernanceAuditLog
    deploy_registry: DeployRegistry
    engine: Engine | None


def build_state_backends(settings: Settings) -> StateBackends:
    """Construye los cinco registros. No toca disco ni red hasta el primer uso.

    Ni los adaptadores JSON (que crean su directorio al primer guardado) ni el
    motor de SQLAlchemy (que abre conexión al primer uso) tienen efectos aquí:
    construir la aplicación sigue sin tocar el mundo exterior.
    """
    if settings.database_url is None:
        logger.info("persistencia_backend", backend="json")
        return StateBackends(
            execution_registry=JsonExecutionRegistry(settings.execution_state_path),
            agent_run_registry=JsonAgentRunRegistry(settings.agent_run_state_path),
            workspace_registry=JsonWorkspaceRegistry(settings.workspace_state_path),
            pipeline_registry=JsonPipelineRegistry(settings.pipeline_state_path),
            ai_provider_registry=JsonAIProviderRegistry(settings.ai_provider_state_path),
            ai_provider_audit_log=JsonAIProviderAuditLog(settings.ai_provider_audit_log_path),
            governance_audit_log=JsonGovernanceAuditLog(settings.governance_audit_log_path),
            deploy_registry=JsonDeployRegistry(settings.deploy_state_path),
            engine=None,
        )

    # Import perezoso: sin `AFA_DATABASE_URL`, SQLAlchemy no se importa siquiera.
    from app.infrastructure.db.engine import build_session_factory, create_db_engine
    from app.infrastructure.state.postgres_agent_run_registry import PostgresAgentRunRegistry
    from app.infrastructure.state.postgres_ai_provider_audit_log import (
        PostgresAIProviderAuditLog,
    )
    from app.infrastructure.state.postgres_ai_provider_registry import (
        PostgresAIProviderRegistry,
    )
    from app.infrastructure.state.postgres_deploy_registry import PostgresDeployRegistry
    from app.infrastructure.state.postgres_execution_registry import PostgresExecutionRegistry
    from app.infrastructure.state.postgres_governance_audit_log import PostgresGovernanceAuditLog
    from app.infrastructure.state.postgres_pipeline_registry import PostgresPipelineRegistry
    from app.infrastructure.state.postgres_workspace_registry import PostgresWorkspaceRegistry

    engine = create_db_engine(settings.database_url.get_secret_value())
    session_factory = build_session_factory(engine)
    # El backend se registra sin la URL: lleva la contraseña embebida.
    logger.info("persistencia_backend", backend="postgres")

    return StateBackends(
        execution_registry=PostgresExecutionRegistry(session_factory),
        agent_run_registry=PostgresAgentRunRegistry(session_factory),
        workspace_registry=PostgresWorkspaceRegistry(session_factory),
        pipeline_registry=PostgresPipelineRegistry(session_factory),
        ai_provider_registry=PostgresAIProviderRegistry(session_factory),
        ai_provider_audit_log=PostgresAIProviderAuditLog(session_factory),
        governance_audit_log=PostgresGovernanceAuditLog(session_factory),
        deploy_registry=PostgresDeployRegistry(session_factory),
        engine=engine,
    )
