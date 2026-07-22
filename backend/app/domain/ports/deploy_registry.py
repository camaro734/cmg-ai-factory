"""Puerto del registro de despliegues (ADR 0017).

Mismo contrato observable que los demás registros: `save_new` exclusivo (un
despliegue no se pisa), `update` atómico usado fase a fase, y `get`/`list_all`
que descartan un registro ilegible en lugar de romper. Vale sobre JSON o
PostgreSQL (ADR 0012); un único cuerpo de tests de contrato corre contra ambos.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.deploy import DeployRun


class DeployAlreadyExistsError(Exception):
    """Ya existe un despliegue con ese identificador."""


class DeployRegistry(ABC):
    @abstractmethod
    def save_new(self, record: DeployRun) -> None:
        """Crea el registro de forma exclusiva. Lanza `DeployAlreadyExistsError`."""

    @abstractmethod
    def update(self, record: DeployRun) -> None:
        """Reemplaza el registro de forma atómica. Se usa fase a fase."""

    @abstractmethod
    def get(self, deploy_id: str) -> DeployRun | None:
        """El despliegue pedido, o None si no hay o es ilegible."""

    @abstractmethod
    def list_all(self) -> tuple[DeployRun, ...]:
        """Todos los despliegues legibles, del más antiguo al más reciente."""
