"""Operaciones Git del Workspace Manager. LOCALES, SIN RED.

Este adaptador **sí escribe**, a diferencia de `LocalRepositoryInspector`. Por
eso tiene su propia lista blanca en lugar de ampliar la de aquel: el inspector
está documentado como de solo lectura, y darle capacidad de escritura sería un
cambio que no se vería al leerlo.

Lo que escribe, y nada más:

- `refs/heads/<rama>` (la rama nueva),
- `.git/worktrees/<nombre>` (los metadatos del worktree),
- el directorio del workspace, bajo el `workspace_path` del proyecto.

`main`, el árbol de trabajo principal, el índice y los ficheros versionados del
repositorio principal quedan intactos.

Tres defensas, como el inspector:

1. `ALLOWED_COMMANDS` limita las formas de comando admitidas, incluido el
   sub-subcomando de `worktree`: `worktree` a secas sería demasiado grueso.
2. `--force` se rechaza en cualquier posición: descartar cambios está fuera de
   alcance en v1, así que no debe existir ni la posibilidad de pasarlo.
3. Entorno con `GIT_SSH_COMMAND=false`, `GIT_TERMINAL_PROMPT=0` y
   `GIT_ASKPASS=`: si algo intentara salir a la red, **falla en vez de
   conectarse**.

No se ejecuta `git worktree prune`: es una limpieza global que podría afectar a
entradas de worktrees que no gestiona la fábrica.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.core.exceptions import ConflictError
from app.core.logging import get_logger
from app.domain.entities.workspace import WorkingTreeState, WorktreeEntry
from app.domain.ports.workspace_git import WorkspaceGit

logger = get_logger(__name__)

# Formas de comando admitidas. Para `worktree` se fija también el segundo token.
ALLOWED_COMMANDS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("worktree", "list"),
        ("worktree", "add"),
        ("worktree", "remove"),
        ("rev-parse",),
        ("status",),
        ("branch",),
    }
)

# Explícito para que se lea de un vistazo qué NO puede hacer este adaptador.
FORBIDDEN_SUBCOMMANDS = frozenset(
    {
        "fetch",
        "pull",
        "push",
        "clone",
        "remote",
        "checkout",
        "switch",
        "commit",
        "merge",
        "rebase",
        "reset",
        "clean",
        "submodule",
    }
)

FORCE_FLAGS = frozenset({"--force", "-f"})

COMMAND_TIMEOUT_SECONDS = 30


class GitCommandNotAllowedError(RuntimeError):
    """Se ha intentado invocar una forma de comando fuera de la lista permitida."""


def _local_only_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    # Cualquier intento de salir por SSH falla en lugar de conectarse.
    env["GIT_SSH_COMMAND"] = "false"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _dirty_paths(lineas: list[str]) -> tuple[str, ...]:
    """Rutas de `git status --porcelain`: dos columnas de estado, espacio, ruta.

    El código de estado (1-2 caracteres) se separa de la ruta por el primer
    espacio, en vez de cortar en una columna fija: `_run` recorta la salida
    completa y la primera línea puede llegar sin su margen izquierdo.

    Un renombrado ('R  antes -> después') aporta ambas rutas. Las rutas con
    caracteres especiales llegan entrecomilladas por git y se dejan tal cual:
    no coincidirán con ningún patrón de tolerancia, que es el lado seguro.
    """
    rutas: list[str] = []
    for linea in lineas:
        _, _, resto = linea.lstrip().partition(" ")
        for parte in resto.split(" -> "):
            recorte = parte.strip()
            if recorte:
                rutas.append(recorte)
    return tuple(rutas)


class LocalWorkspaceGit(WorkspaceGit):
    # --- Lectura ------------------------------------------------------------

    def list_worktrees(self, repository: Path) -> tuple[WorktreeEntry, ...]:
        salida = self._run(repository, "worktree", "list", "--porcelain")
        if salida is None:
            return ()
        return self._parse_worktrees(salida)

    def path_is_free(self, path: Path) -> bool:
        return not path.exists()

    def worktree_exists(self, path: Path) -> bool:
        return path.is_dir()

    def branch_exists(self, repository: Path, branch: str) -> bool:
        """Comprueba `refs/heads/<branch>` en disco. Nunca consulta la red."""
        resultado = self._run(
            repository, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"
        )
        return resultado is not None

    def working_tree_state(self, path: Path) -> WorkingTreeState | None:
        salida = self._run(path, "status", "--porcelain")
        if salida is None:
            return None

        lineas = [linea for linea in salida.splitlines() if linea.strip()]
        return WorkingTreeState(
            is_clean=not lineas,
            has_untracked=any(linea.startswith("??") for linea in lineas),
            dirty_paths=_dirty_paths(lineas),
        )

    # --- Escritura ----------------------------------------------------------

    def add_worktree(self, repository: Path, path: Path, branch: str, base: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)

        resultado = self._run(repository, "worktree", "add", "-b", branch, str(path), base)
        if resultado is None:
            raise ConflictError(
                "No se ha podido crear el workspace. Puede que la rama o la ruta "
                "ya existan en el repositorio."
            )

        logger.info("worktree_creado", branch=branch, base=base)

    def remove_worktree(self, repository: Path, path: Path) -> None:
        """Sin `--force`. Git se niega si el árbol tiene cambios.

        No borra la rama, y no se ejecuta ninguna limpieza global.
        """
        resultado = self._run(repository, "worktree", "remove", str(path))
        if resultado is None:
            raise ConflictError(
                "No se ha podido eliminar el workspace. Es posible que tenga cambios sin confirmar."
            )

        logger.info("worktree_eliminado", branch_preserved=True)

    # --- Interno ------------------------------------------------------------

    @staticmethod
    def _parse_worktrees(salida: str) -> tuple[WorktreeEntry, ...]:
        """Interpreta `git worktree list --porcelain`.

        Los bloques se separan por líneas en blanco. El primero es siempre el
        worktree principal, y así es como se distingue: no por comparar rutas.
        """
        entradas: list[WorktreeEntry] = []
        ruta: Path | None = None
        rama: str | None = None

        def cerrar() -> None:
            nonlocal ruta, rama
            if ruta is not None:
                entradas.append(WorktreeEntry(path=ruta, branch=rama, is_main=not entradas))
            ruta, rama = None, None

        for linea in salida.splitlines():
            if not linea.strip():
                cerrar()
            elif linea.startswith("worktree "):
                cerrar()
                ruta = Path(linea.removeprefix("worktree ").strip())
            elif linea.startswith("branch "):
                rama = linea.removeprefix("branch ").strip()
                rama = rama.removeprefix("refs/heads/")

        cerrar()
        return tuple(entradas)

    def _validate(self, argv: tuple[str, ...]) -> None:
        if not argv:
            raise GitCommandNotAllowedError("No se ha indicado ningún subcomando de git.")

        if argv[0] in FORBIDDEN_SUBCOMMANDS:
            raise GitCommandNotAllowedError(
                f"El subcomando de git '{argv[0]}' está prohibido en el Workspace Manager."
            )

        forma = (argv[0], argv[1]) if argv[0] == "worktree" and len(argv) > 1 else (argv[0],)
        if forma not in ALLOWED_COMMANDS:
            raise GitCommandNotAllowedError(f"La forma de comando git {forma} no está permitida.")

        if any(arg in FORCE_FLAGS for arg in argv):
            raise GitCommandNotAllowedError(
                "No se admite '--force': el descarte de cambios está fuera de alcance."
            )

    def _run(self, cwd: Path, *argv: str) -> str | None:
        """Ejecuta un comando git permitido. None si falla."""
        self._validate(argv)

        try:
            resultado = subprocess.run(
                ["git", *argv],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=_local_only_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("git_workspace_fallido", subcommand=argv[0], error=type(exc).__name__)
            return None

        if resultado.returncode != 0:
            # El stderr se queda aquí: puede contener rutas absolutas.
            logger.warning(
                "git_workspace_error",
                subcommand=argv[0],
                returncode=resultado.returncode,
                stderr=resultado.stderr.strip()[:500],
            )
            return None

        return resultado.stdout.strip()
