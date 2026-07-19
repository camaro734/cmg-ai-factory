"""Puerto del registro de workspaces.

Git ya sabe qué worktrees existen, pero no sabe **cuáles son nuestros** ni con
qué rama base o por orden de quién se crearon. Eso es lo que guarda el registro.

Consecuencia deliberada (ADR 0007): un worktree sin registro se considera **no
gestionado** y el Workspace Manager nunca lo elimina.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.workspace import WorkspaceId, WorkspaceRecord


class WorkspaceRegistry(ABC):
    @abstractmethod
    def save(self, record: WorkspaceRecord) -> None:
        """Guarda el registro de forma atómica y con permisos restrictivos."""

    @abstractmethod
    def get(self, workspace_id: WorkspaceId) -> WorkspaceRecord | None: ...

    @abstractmethod
    def list_all(self) -> tuple[WorkspaceRecord, ...]:
        """Registros legibles. Los ilegibles se omiten, no rompen el listado."""

    @abstractmethod
    def delete(self, workspace_id: WorkspaceId) -> None: ...
