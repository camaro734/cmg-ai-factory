"""Consultas de workspaces. Solo lectura.

Un registro cuyo worktree ya no existe **no es un error**: es un registro
huérfano, y se informa con un warning. En v1 no se limpia solo (ADR 0007):
borrar automáticamente estado que no entendemos es justo lo que no queremos.
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.workspace import Workspace, WorkspaceId, WorkspaceRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry

WORKSPACE_NOT_FOUND = "No existe el workspace solicitado."

ORPHAN_WARNING = (
    "El registro existe pero el worktree no está presente en disco (registro huérfano)."
)
UNKNOWN_STATE_WARNING = "No se ha podido determinar el estado del árbol de trabajo."
UNTRACKED_WARNING = "El workspace contiene ficheros sin seguimiento."


class _WorkspaceReader:
    def __init__(self, git: WorkspaceGit, registry: WorkspaceRegistry) -> None:
        self._git = git
        self._registry = registry

    def _to_workspace(self, record: WorkspaceRecord) -> Workspace:
        if not self._git.worktree_exists(record.path):
            return Workspace(record=record, exists=False, warnings=(ORPHAN_WARNING,))

        estado = self._git.working_tree_state(record.path)
        if estado is None:
            return Workspace(record=record, exists=True, warnings=(UNKNOWN_STATE_WARNING,))

        warnings = (UNTRACKED_WARNING,) if estado.has_untracked else ()
        return Workspace(record=record, exists=True, state=estado, warnings=warnings)


class ListWorkspaces(_WorkspaceReader):
    def execute(self) -> tuple[Workspace, ...]:
        """Solo workspaces gestionados. Un worktree ajeno no aparece aquí."""
        return tuple(self._to_workspace(record) for record in self._registry.list_all())


class GetWorkspace(_WorkspaceReader):
    def execute(self, workspace_id: str) -> Workspace:
        try:
            identificador = WorkspaceId(workspace_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso
            # para quien llama: no existe.
            raise NotFoundError(WORKSPACE_NOT_FOUND) from exc

        record = self._registry.get(identificador)
        if record is None:
            raise NotFoundError(WORKSPACE_NOT_FOUND)

        return self._to_workspace(record)
