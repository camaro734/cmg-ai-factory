"""Puerto del registro de ejecuciones de agente.

Sin base de datos (ADR 0003): un fichero JSON por ejecución de agente.

`save_new` y `update` están separados por el mismo motivo que en los registros
anteriores: crear no debe poder sobrescribir un resultado previo **ni siquiera si
dos peticiones llegan a la vez**, así que la exclusividad tiene que arbitrarla el
sistema de ficheros y no una comprobación que otra petición pueda adelantar.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.agent_run import AgentRunId, AgentRunRecord


class AgentRunAlreadyExistsError(Exception):
    """Ya existe un registro para ese `agent_run_request_id`. Lo lanza `save_new`."""


class AgentRunRegistry(ABC):
    @abstractmethod
    def save_new(self, record: AgentRunRecord) -> None:
        """Crea el registro. Lanza AgentRunAlreadyExistsError si ya existía."""

    @abstractmethod
    def update(self, record: AgentRunRecord) -> None:
        """Reemplaza un registro existente, de forma atómica."""

    @abstractmethod
    def get(self, agent_run_id: AgentRunId) -> AgentRunRecord | None: ...

    @abstractmethod
    def list_all(self) -> tuple[AgentRunRecord, ...]:
        """Registros legibles. Los ilegibles se omiten, no rompen el listado."""
