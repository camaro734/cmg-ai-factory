"""Puerto del registro de ejecuciones de comando.

Sin base de datos (ADR 0003): un fichero JSON por ejecución de comando.

`save_new` y `update` están separados por el mismo motivo que en el registro de
ejecuciones: crear no debe poder sobrescribir un resultado anterior **ni
siquiera si dos peticiones llegan a la vez**, así que la exclusividad tiene que
arbitrarla el sistema de ficheros y no una comprobación previa que otra petición
pueda adelantar.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.command_run import CommandRunId, CommandRunRecord


class CommandRunAlreadyExistsError(Exception):
    """Ya existe un registro para ese `run_request_id`. Lo lanza `save_new`."""


class CommandRunRegistry(ABC):
    @abstractmethod
    def save_new(self, record: CommandRunRecord) -> None:
        """Crea el registro. Lanza CommandRunAlreadyExistsError si ya existía."""

    @abstractmethod
    def update(self, record: CommandRunRecord) -> None:
        """Reemplaza un registro existente, de forma atómica."""

    @abstractmethod
    def get(self, run_id: CommandRunId) -> CommandRunRecord | None: ...

    @abstractmethod
    def list_all(self) -> tuple[CommandRunRecord, ...]:
        """Registros legibles. Los ilegibles se omiten, no rompen el listado."""
