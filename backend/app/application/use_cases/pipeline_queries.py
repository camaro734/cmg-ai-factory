"""Consulta del estado de un pipeline. Solo lectura (ADR 0014).

Devuelve el registro del pipeline de una ejecución —sus fases con estado y marcas
de tiempo, y la salida tipada de cada una—, para que la interfaz haga seguimiento
sin combinar tres endpoints. No añade ningún dato: lee el `PipelineRegistry`.
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.execution import ExecutionId
from app.domain.entities.pipeline import PipelineRun
from app.domain.exceptions import DomainValidationError
from app.domain.ports.pipeline_registry import PipelineRegistry

PIPELINE_NOT_FOUND = "No existe un pipeline para esa ejecución."


class GetPipeline:
    def __init__(self, pipelines: PipelineRegistry) -> None:
        self._pipelines = pipelines

    def execute(self, execution_id: str) -> PipelineRun:
        try:
            # Un identificador mal formado y uno inexistente son el mismo caso.
            ExecutionId(execution_id)
        except DomainValidationError as exc:
            raise NotFoundError(PIPELINE_NOT_FOUND) from exc

        record = self._pipelines.get(execution_id)
        if record is None:
            raise NotFoundError(PIPELINE_NOT_FOUND)
        return record
