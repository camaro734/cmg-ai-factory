"""Puerto del registro de ejecuciones.

Sin base de datos (ADR 0003): un fichero JSON por ejecución.

`save_new` y `update` están separados a propósito. Crear una ejecución no debe
poder sobrescribir otra existente **ni siquiera si dos peticiones llegan a la
vez**, así que `save_new` debe fallar si el registro ya existe, de forma atómica
y no como una comprobación previa que otra petición pueda adelantar.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.execution import ExecutionId, ExecutionRecord


class ExecutionAlreadyExistsError(Exception):
    """Ya existe un registro para esa ejecución. Lo lanza `save_new`."""


class ExecutionRegistry(ABC):
    @abstractmethod
    def save_new(self, record: ExecutionRecord) -> None:
        """Crea el registro. Lanza ExecutionAlreadyExistsError si ya existía.

        La creación debe ser atómica y exclusiva: dos llamadas simultáneas con
        el mismo identificador no pueden tener éxito las dos.
        """

    @abstractmethod
    def update(self, record: ExecutionRecord) -> None:
        """Reemplaza un registro existente, de forma atómica."""

    @abstractmethod
    def get(self, execution_id: ExecutionId) -> ExecutionRecord | None: ...

    @abstractmethod
    def list_all(self) -> tuple[ExecutionRecord, ...]:
        """Registros legibles. Los ilegibles se omiten, no rompen el listado."""
