"""Entidad Agent: un agente de IA con un rol y un proveedor asignados.

Estructura únicamente. La ejecución de agentes no está implementada.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class AgentRole(StrEnum):
    CTO = "cto"
    SECURITY = "security"
    DEVELOPER = "developer"
    REVIEWER = "reviewer"
    QA = "qa"
    # Produce el mockup HTML de una tarea visual antes del developer (ADR 0019).
    # Es un agente de rol sobre LLM: solo lee su contexto y devuelve datos.
    DESIGNER = "designer"
    # Produce el informe de investigación previa de una tarea (ADR 0020). Es un
    # agente de rol sobre LLM: solo lee su contexto y devuelve datos; su única
    # ventana adicional al mundo es el puerto de búsqueda web, de solo lectura.
    RESEARCHER = "researcher"


@dataclass(frozen=True, slots=True)
class Agent:
    name: str
    role: AgentRole
    provider: str
    model: str
    capabilities: tuple[str, ...] = field(default_factory=tuple)
