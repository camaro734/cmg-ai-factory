"""Consultas de ejecuciones de comando. Solo lectura.

No hay avisos calculados como en el Execution Engine: una ejecución de comando
que quedó en `running` sí es informativa por sí sola —significa que el proceso
del servidor se interrumpió—, pero en v1 no se toca ni se reinterpreta. Lo dice
el estado, y decide una persona.
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.command_run import CommandRunId, CommandRunRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.command_run_registry import CommandRunRegistry

COMMAND_RUN_NOT_FOUND = "No existe la ejecución de comando solicitada."


class _CommandRunReader:
    def __init__(self, registry: CommandRunRegistry) -> None:
        self._registry = registry


class ListCommandRuns(_CommandRunReader):
    def execute(self) -> tuple[CommandRunRecord, ...]:
        return self._registry.list_all()


class GetCommandRun(_CommandRunReader):
    def execute(self, run_id: str) -> CommandRunRecord:
        try:
            identificador = CommandRunId(run_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso
            # para quien llama: no existe.
            raise NotFoundError(COMMAND_RUN_NOT_FOUND) from exc

        record = self._registry.get(identificador)
        if record is None:
            raise NotFoundError(COMMAND_RUN_NOT_FOUND)
        return record
