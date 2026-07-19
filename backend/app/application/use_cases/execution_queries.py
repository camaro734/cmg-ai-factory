"""Consultas de ejecuciones. Solo lectura.

Una ejecución que lleva demasiado tiempo en `preparing_workspace` casi con
seguridad viene de un proceso interrumpido. **No se recupera, no se modifica y
no se borra nada** (ADR 0008): se añade un aviso auditable y decide una persona.

Los avisos los calcula `execution_rules.warnings_for`, el mismo que usan los
comandos: una ejecución dice lo mismo recién creada que consultada después.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.exceptions import NotFoundError
from app.domain.entities.execution import Execution, ExecutionId, ExecutionRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.services import execution_rules

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."


class _ExecutionReader:
    def __init__(self, registry: ExecutionRegistry) -> None:
        self._registry = registry

    @staticmethod
    def _to_execution(record: ExecutionRecord, now: datetime) -> Execution:
        return Execution(record=record, warnings=execution_rules.warnings_for(record, now))


class ListExecutions(_ExecutionReader):
    def execute(self) -> tuple[Execution, ...]:
        ahora = datetime.now(UTC)
        return tuple(self._to_execution(record, ahora) for record in self._registry.list_all())


class GetExecution(_ExecutionReader):
    def execute(self, execution_id: str) -> Execution:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso
            # para quien llama: no existe.
            raise NotFoundError(EXECUTION_NOT_FOUND) from exc

        record = self._registry.get(identificador)
        if record is None:
            raise NotFoundError(EXECUTION_NOT_FOUND)

        return self._to_execution(record, datetime.now(UTC))
