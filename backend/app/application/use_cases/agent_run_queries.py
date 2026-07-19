"""Consultas de ejecuciones de agente. Solo lectura.

Los avisos no se calculan aquí: se guardaron con el registro al terminar, para
que una ejecución de agente diga lo mismo justo después de acabar y una semana
más tarde. Es distinto del Execution Engine, donde el aviso depende del tiempo
transcurrido; aquí depende del desenlace, que ya no cambia.
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.agent_run import AgentRunId, AgentRunRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_run_registry import AgentRunRegistry

AGENT_RUN_NOT_FOUND = "No existe la ejecución de agente solicitada."


class _AgentRunReader:
    def __init__(self, registry: AgentRunRegistry) -> None:
        self._registry = registry


class ListAgentRuns(_AgentRunReader):
    def execute(self) -> tuple[AgentRunRecord, ...]:
        return self._registry.list_all()


class GetAgentRun(_AgentRunReader):
    def execute(self, agent_run_id: str) -> AgentRunRecord:
        try:
            identificador = AgentRunId(agent_run_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso
            # para quien llama: no existe.
            raise NotFoundError(AGENT_RUN_NOT_FOUND) from exc

        record = self._registry.get(identificador)
        if record is None:
            raise NotFoundError(AGENT_RUN_NOT_FOUND)
        return record
