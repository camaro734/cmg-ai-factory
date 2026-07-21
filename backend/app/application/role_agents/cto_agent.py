"""Agente CTO: descompone una petición ambigua en tareas concretas.

Es el único agente de rol cuyo contrato de salida se valida con **pydantic** y
admite **un reintento**: el modelo debe devolver un JSON con la forma exacta de
`_BreakdownModel`. Si el primer intento no valida, se le pide una vez más,
recordándole el formato; si el segundo tampoco valida, se lanza `RoleAgentError`
y **nunca** se devuelve una salida a medias.

La descomposición no fija el riesgo definitivo de nada: cada tarea que produce
vuelve a pasar por el planner determinista y sus `planning_rules` (ver ADR 0013).
`estimated_risk` es solo la opinión del CTO, útil para ordenar y priorizar.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.ports.llm_provider import LLMProvider, Message
from app.domain.ports.role_agent import (
    ProposedTask,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
    TaskBreakdown,
    TaskType,
)
from app.domain.services import role_agent_rules

logger = get_logger(__name__)

_CORRECCION = (
    "Tu respuesta anterior no era un JSON válido con la forma pedida. Responde "
    "EXCLUSIVAMENTE con el objeto JSON, sin texto antes ni después."
)


class _ProposedTaskModel(BaseModel):
    """Esquema de una tarea tal y como la devuelve el modelo. Estricto."""

    model_config = ConfigDict(extra="forbid")

    project: ProjectKey
    type: TaskType
    estimated_risk: RiskLevel
    description: str


class _BreakdownModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks: list[_ProposedTaskModel]


class TaskDecomposerAgent(RoleAgent[TaskBreakdown]):
    """CTO: convierte una `WorkRequest` ambigua en una lista de tareas concretas."""

    role = AgentRole.CTO

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> TaskBreakdown:
        mensajes = role_agent_rules.build_cto_messages(self._system_prompt, context)

        resultado = await self._provider.complete(mensajes, model=self._model)
        breakdown = self._try_parse(resultado.content)
        if breakdown is not None:
            return breakdown

        # Un único reintento, recordándole el formato.
        logger.info("cto_reintento_json", work_request_id=context.request.id)
        reintento = [*mensajes, Message(role="user", content=_CORRECCION)]
        resultado = await self._provider.complete(reintento, model=self._model)
        breakdown = self._try_parse(resultado.content)
        if breakdown is not None:
            return breakdown

        raise RoleAgentError("El CTO no ha devuelto una descomposición válida tras el reintento.")

    def _try_parse(self, content: str) -> TaskBreakdown | None:
        """Valida el JSON con pydantic y lo traduce al contrato del dominio.

        Devuelve `None` —para que quien llama decida reintentar o rendirse— si el
        modelo no ha producido algo válido, incluida una lista de tareas vacía o
        una que viole las invariantes del dominio (p. ej. riesgo 'blocked').
        """
        try:
            modelo = _BreakdownModel.model_validate_json(content)
        except ValidationError:
            return None

        try:
            tareas = tuple(
                ProposedTask(
                    project=t.project,
                    type=t.type,
                    estimated_risk=t.estimated_risk,
                    description=t.description,
                )
                for t in modelo.tasks
            )
            return TaskBreakdown(tasks=tareas)
        except DomainValidationError:
            # Una invariante del dominio violada (lista vacía, riesgo 'blocked'...)
            # también cuenta como salida no válida: se reintenta o se rinde.
            return None
