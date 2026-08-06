"""Reglas puras del Workspace Manager.

Sin E/S, sin subprocesos: solo cálculo de identificadores y comprobaciones de
contención de rutas. Todo lo que decide si una ruta puede tocarse vive aquí,
para que se pueda probar exhaustivamente sin crear un solo fichero.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.domain.entities.ai_branch import AI_BRANCH_PREFIX, AiBranch
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId

# Longitud del hash de rama incrustado en el identificador. No es un secreto:
# solo evita que dos ramas distintas produzcan el mismo slug legible.
BRANCH_HASH_LENGTH = 12

MAX_SLUG_LENGTH = 32


def _slug(branch: AiBranch) -> str:
    """Parte legible del identificador, derivada de la rama sin el prefijo."""
    resto = branch.value[len(AI_BRANCH_PREFIX) :]
    limpio = re.sub(r"[^a-z0-9]+", "-", resto).strip("-")
    recortado = limpio[:MAX_SLUG_LENGTH].strip("-")
    # Una rama como 'ai/...' sin caracteres alfanuméricos no puede existir
    # (AiBranch lo impide), pero el identificador no debe depender de eso.
    return recortado or "workspace"


def branch_hash(branch: AiBranch) -> str:
    """SHA-256 truncado del nombre completo de la rama.

    Desambigua: 'ai/feat/x' y 'ai/feat-x' comparten slug pero no hash.
    """
    digest = hashlib.sha256(branch.value.encode("utf-8")).hexdigest()
    return digest[:BRANCH_HASH_LENGTH]


def build_workspace_id(project_key: ProjectKey, branch: AiBranch) -> WorkspaceId:
    """Identificador determinista: mismo proyecto y misma rama, mismo id."""
    return WorkspaceId(f"{project_key.value}--{_slug(branch)}--{branch_hash(branch)}")


def workspace_directory(workspace_path: Path, workspace_id: WorkspaceId) -> Path:
    """Directorio del workspace dentro del `workspace_path` del proyecto."""
    return workspace_path / workspace_id.value


def resolve(path: Path) -> Path:
    """Resuelve enlaces simbólicos y '..' sin exigir que la ruta exista.

    Se resuelve **antes** de comparar: un enlace dentro de `workspace_path` que
    apuntara fuera no debe poder colarse como si estuviera dentro.
    """
    return path.resolve(strict=False)


def is_within(path: Path, root: Path) -> bool:
    """True si `path`, ya resuelta, cuelga estrictamente de `root`."""
    resuelta = resolve(path)
    raiz = resolve(root)
    return resuelta != raiz and resuelta.is_relative_to(raiz)


def is_ai_branch(branch: str | None) -> bool:
    return branch is not None and branch.startswith(AI_BRANCH_PREFIX)


# Ficheros que la interfaz de equipo reescribía en caliente antes del ADR 0021
# (las reasignaciones viven ahora en `state/`, fuera del árbol). La tolerancia
# se conserva para los checkouts que aún arrastren esa deriva de la época
# anterior: no contamina los worktrees, que nacen del estado confirmado.
TEAM_MANAGED_FILE = re.compile(r"^agents/[a-z0-9_-]+/agent\.yaml$")


def blocking_dirty_paths(dirty_paths: tuple[str, ...]) -> tuple[str, ...]:
    """Rutas sucias que impiden crear un workspace desde el repositorio de origen.

    Tolera únicamente la deriva de los ficheros gestionados por la interfaz de
    equipo; cualquier otra ruta bloquea. Con la tupla vacía devuelve vacío: la
    decisión sobre un árbol sucio sin rutas enumeradas (estado desconocido) no
    es de esta función, sino de quien la llama.
    """
    return tuple(ruta for ruta in dirty_paths if not TEAM_MANAGED_FILE.match(ruta))
