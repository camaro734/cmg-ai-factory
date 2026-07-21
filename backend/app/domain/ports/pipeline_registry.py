"""Puerto del registro de pipelines (ADR 0014).

Mismo contrato observable que el registro de ejecuciones: `save_new` es
exclusivo (un pipeline por ejecución, y no se sobrescribe), `update` es atómico,
y `get`/`list_all` descartan un registro que no se pueda reconstruir como entidad
válida en lugar de romper. Vale tanto sobre ficheros JSON como sobre PostgreSQL
(ADR 0012): un único cuerpo de tests de contrato se ejecuta contra ambos.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.pipeline import PipelineRun


class PipelineAlreadyExistsError(Exception):
    """Ya existe un pipeline para esa ejecución. Un resultado anterior no se pisa."""


class PipelineRegistry(ABC):
    @abstractmethod
    def save_new(self, record: PipelineRun) -> None:
        """Crea el registro de forma exclusiva. Lanza `PipelineAlreadyExistsError`.

        La exclusividad la arbitra el sistema de ficheros (`O_EXCL`) o la clave
        primaria (Postgres), no una comprobación previa que otra petición pueda
        adelantar.
        """

    @abstractmethod
    def update(self, record: PipelineRun) -> None:
        """Reemplaza el registro de forma atómica. Se usa fase a fase."""

    @abstractmethod
    def get(self, execution_id: str) -> PipelineRun | None:
        """El pipeline de una ejecución, o None si no hay o es ilegible."""

    @abstractmethod
    def list_all(self) -> tuple[PipelineRun, ...]:
        """Todos los pipelines legibles. Omite los que no se puedan reconstruir."""
