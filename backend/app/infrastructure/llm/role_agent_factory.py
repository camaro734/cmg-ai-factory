"""Construcción de los agentes de rol sobre LLM a partir del catálogo.

Toma el `YamlAgentCatalog` (qué agentes hay, con qué modelo y prompt) y el
`ProviderResolver` (con qué credencial se habla con cada proveedor) y devuelve
los tres agentes ya cableados. Como el resolver entrega un **proxy perezoso**,
esto funciona igual con credenciales reales del panel que con el stub: la clave
se resuelve en cada `complete()`, no aquí.

Es puro cableado —el sitio donde la aplicación se compone—, por eso vive en
infraestructura y puede importar tanto los agentes (aplicación) como el resolver.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.application.role_agents.cto_agent import TaskDecomposerAgent
from app.application.role_agents.designer_agent import MockupDesignerAgent
from app.application.role_agents.reviewer_agent import ReportWriterAgent
from app.application.role_agents.security_agent import SecurityReviewerAgent
from app.core.exceptions import ConfigurationError
from app.domain.entities.agent import AgentRole
from app.domain.ports.llm_provider import LLMProvider
from app.infrastructure.config_files.yaml_agent_catalog import AgentExecution, YamlAgentCatalog
from app.infrastructure.llm.resolver import ProviderResolver


@dataclass(frozen=True, slots=True)
class RoleAgents:
    """Los agentes de rol sobre LLM, ya construidos y tipados."""

    cto: TaskDecomposerAgent
    security: SecurityReviewerAgent
    reviewer: ReportWriterAgent
    designer: MockupDesignerAgent


@dataclass(frozen=True, slots=True)
class _LlmParams:
    provider: LLMProvider
    model: str
    system_prompt: str


def build_role_agents(catalog: YamlAgentCatalog, resolver: ProviderResolver) -> RoleAgents:
    """Construye los tres agentes LLM declarados en el catálogo."""
    cto = _llm_params(catalog, AgentRole.CTO, resolver)
    security = _llm_params(catalog, AgentRole.SECURITY, resolver)
    reviewer = _llm_params(catalog, AgentRole.REVIEWER, resolver)
    designer = _llm_params(catalog, AgentRole.DESIGNER, resolver)
    return RoleAgents(
        cto=TaskDecomposerAgent(cto.provider, model=cto.model, system_prompt=cto.system_prompt),
        security=SecurityReviewerAgent(
            security.provider, model=security.model, system_prompt=security.system_prompt
        ),
        reviewer=ReportWriterAgent(
            reviewer.provider, model=reviewer.model, system_prompt=reviewer.system_prompt
        ),
        designer=MockupDesignerAgent(
            designer.provider, model=designer.model, system_prompt=designer.system_prompt
        ),
    )


def _llm_params(
    catalog: YamlAgentCatalog, role: AgentRole, resolver: ProviderResolver
) -> _LlmParams:
    definicion = catalog.get(role)
    if definicion is None:
        raise ConfigurationError(f"No hay agente declarado para el rol '{role.value}'.")
    if definicion.execution is not AgentExecution.LLM_PROVIDER:
        raise ConfigurationError(
            f"El rol '{role.value}' no ejecuta sobre LLM y no puede construirse como agente de rol."
        )
    if definicion.prompt is None:  # el cargador ya lo garantiza; defensa en profundidad
        raise ConfigurationError(f"El agente '{role.value}' no tiene prompt de sistema cargado.")

    return _LlmParams(
        provider=resolver.resolve(definicion.agent.provider),
        model=definicion.agent.model,
        system_prompt=definicion.prompt,
    )
