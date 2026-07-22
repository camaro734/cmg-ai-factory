"""Entidades del Workspace Manager.

Un *workspace* es un worktree de Git creado por la fábrica bajo el
`workspace_path` del proyecto, con una rama `ai/*` propia. El repositorio
principal no se toca: `git worktree add` solo escribe metadatos en `.git`.

`WorkspaceRecord` es lo que se persiste (ver ADR 0007); `Workspace` es lo que
se devuelve, y añade el estado vivo del árbol de trabajo.

Ojo con `path`: está en las entidades porque el adaptador lo necesita, pero
**ningún schema de la API lo expone** (ADR 0006).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError

# <proyecto>--<slug legible>--<hash corto de la rama>
#
# Sin puntos ni barras a propósito: el identificador llega desde la URL y se
# usa como nombre de directorio, así que no debe poder expresar una travesía.
WORKSPACE_ID_PATTERN = re.compile(r"^[a-z0-9]+--[a-z0-9][a-z0-9\-]*--[0-9a-f]{12}$")


@dataclass(frozen=True, slots=True)
class WorkspaceId:
    value: str

    def __post_init__(self) -> None:
        if not WORKSPACE_ID_PATTERN.match(self.value):
            raise DomainValidationError("El identificador de workspace no tiene un formato válido.")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class WorkingTreeState:
    """Estado del árbol de trabajo de un worktree.

    `is_clean` es falso si hay cambios de cualquier tipo. `has_untracked` se
    separa porque un workspace con solo ficheros sin seguimiento parece limpio a
    ojo y no lo está: borrarlo perdería trabajo.

    `dirty_paths` enumera las rutas con cambios, relativas al repositorio, tal
    y como las da `git status --porcelain`. Puede quedar vacía aunque
    `is_clean` sea falso (un adaptador que no sabe enumerarlas): quien decida
    sobre ellas debe tratar esa ausencia como estado desconocido, no como
    limpieza.
    """

    is_clean: bool
    has_untracked: bool
    dirty_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WorktreeEntry:
    """Una entrada de `git worktree list`."""

    path: Path
    branch: str | None
    is_main: bool


@dataclass(frozen=True, slots=True)
class WorkspaceRecord:
    """Lo que la fábrica guarda de un workspace. Nunca contiene secretos."""

    workspace_id: WorkspaceId
    project_key: ProjectKey
    branch: AiBranch
    base_branch: str
    path: Path
    created_at: datetime
    created_by: str

    def __post_init__(self) -> None:
        if not self.path.is_absolute():
            raise DomainValidationError("La ruta del workspace debe ser absoluta.")
        if not self.created_by.strip():
            raise DomainValidationError("El workspace debe registrar quién lo creó.")
        if not self.base_branch.strip():
            raise DomainValidationError("El workspace debe registrar su rama base.")


@dataclass(frozen=True, slots=True)
class Workspace:
    """Un workspace con su estado actual."""

    record: WorkspaceRecord
    exists: bool
    state: WorkingTreeState | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def clean(self) -> bool | None:
        """None cuando no se ha podido determinar (por ejemplo, registro huérfano)."""
        if self.state is None:
            return None
        return self.state.is_clean
