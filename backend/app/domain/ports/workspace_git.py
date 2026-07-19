"""Puerto de operaciones Git del Workspace Manager.

Contrato **estrictamente local**. Ninguna implementación puede hacer `fetch`,
`pull`, `push`, `clone`, `remote`, `checkout`, `commit`, `merge`, `rebase`,
`reset` ni `clean`.

Lo único que escribe es `add_worktree` —que crea una rama y un worktree— y
`remove_worktree`. `remove_worktree` **no admite `--force`**: un workspace con
cambios no se borra en v1 (ver ADR 0007).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.domain.entities.workspace import WorkingTreeState, WorktreeEntry


class WorkspaceGit(ABC):
    @abstractmethod
    def list_worktrees(self, repository: Path) -> tuple[WorktreeEntry, ...]:
        """Worktrees registrados en el repositorio. El primero es el principal."""

    @abstractmethod
    def path_is_free(self, path: Path) -> bool:
        """True si no hay nada en esa ruta.

        Vive en este puerto —y no en el caso de uso— para que la capa de
        aplicación no toque el sistema de ficheros.
        """

    @abstractmethod
    def worktree_exists(self, path: Path) -> bool:
        """True si el directorio del workspace sigue presente en disco."""

    @abstractmethod
    def branch_exists(self, repository: Path, branch: str) -> bool:
        """True si `refs/heads/<branch>` existe **en local**. Nunca consulta la red."""

    @abstractmethod
    def working_tree_state(self, path: Path) -> WorkingTreeState | None:
        """Estado del árbol. None si no se ha podido determinar."""

    @abstractmethod
    def add_worktree(self, repository: Path, path: Path, branch: str, base: str) -> None:
        """Crea la rama y el worktree, incluidos los directorios padre.

        Lanza `ConflictError` si git falla, con un mensaje nuestro: el stderr
        puede contener rutas absolutas y se queda en el log.
        """

    @abstractmethod
    def remove_worktree(self, repository: Path, path: Path) -> None:
        """Elimina el worktree. Sin `--force`: Git se niega si hay cambios.

        No borra la rama: eso podría perder commits.
        """
