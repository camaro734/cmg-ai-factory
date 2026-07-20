"""Consulta del estado agregado de una ejecución en segundo plano. Solo lectura.

No añade ningún dato nuevo: combina `ExecutionRegistry`, `AgentRunRegistry` y
`DeliveryRegistry` —las tres fuentes de verdad existentes— en la vista que la
interfaz necesita para hacer seguimiento sin repetir esta lógica ella misma
(fase 1 del sistema de ejecuciones en segundo plano).
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.execution import ExecutionId
from app.domain.entities.run_status import RunStatus
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_run_registry import AgentRunRegistry
from app.domain.ports.delivery_progress import DeliveryProgress
from app.domain.ports.delivery_registry import DeliveryRegistry
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.services import run_status_rules

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."


class GetExecutionRunStatus:
    def __init__(
        self,
        executions: ExecutionRegistry,
        agent_runs: AgentRunRegistry,
        deliveries: DeliveryRegistry,
        progress: DeliveryProgress,
    ) -> None:
        self._executions = executions
        self._agent_runs = agent_runs
        self._deliveries = deliveries
        self._progress = progress

    def execute(self, execution_id: str) -> RunStatus:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso.
            raise NotFoundError(EXECUTION_NOT_FOUND) from exc

        ejecucion = self._executions.get(identificador)
        if ejecucion is None:
            raise NotFoundError(EXECUTION_NOT_FOUND)

        candidatos = [
            run for run in self._agent_runs.list_all() if run.execution_id == execution_id
        ]
        # "Más reciente" por `started_at`, igual que `delivery_rules.latest_deliverable_run`:
        # si se relanzó el agente, lo que importa para el seguimiento es el
        # último intento, con éxito o sin él.
        ultimo = max(candidatos, key=lambda run: run.started_at) if candidatos else None

        entrega = self._deliveries.get(execution_id)
        fase_en_curso = self._progress.get(execution_id)

        return run_status_rules.compute(ejecucion, ultimo, entrega, fase_en_curso)
