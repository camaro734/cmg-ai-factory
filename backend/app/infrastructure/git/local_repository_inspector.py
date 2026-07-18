"""Inspección de repositorios locales. SOLO LECTURA, SIN RED.

Garantías, en tres capas:

1. `ALLOWED_SUBCOMMANDS` limita lo que puede invocarse; cualquier otra cosa
   lanza antes de llegar a `subprocess`.
2. El entorno se construye con `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=` y
   `GIT_SSH_COMMAND=false`, de modo que si algún día se colara un comando de
   red, fallaría en lugar de conectarse.
3. `ahead`/`behind` se calculan contra `refs/remotes/origin/<rama>`, una
   referencia que ya está en disco. Si no existe, se devuelve un warning; nunca
   se hace `fetch` para obtenerla.

Nada de lo que hay aquí escribe en el repositorio: sin checkout, sin fetch, sin
pull, sin ramas, sin índice, sin worktrees.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.repository_status import RepositoryStatus
from app.domain.ports.repository_inspector import RepositoryInspector

logger = get_logger(__name__)

# Solo subcomandos de lectura. `rev-list` cuenta commits; no modifica nada.
ALLOWED_SUBCOMMANDS = frozenset({"rev-parse", "branch", "status", "remote", "rev-list"})

COMMAND_TIMEOUT_SECONDS = 10


class GitCommandNotAllowedError(RuntimeError):
    """Se ha intentado invocar un subcomando de git fuera de la lista permitida."""


def _read_only_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    # Si algo intentara salir a la red por SSH, esto lo hace fallar.
    env["GIT_SSH_COMMAND"] = "false"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


class LocalRepositoryInspector(RepositoryInspector):
    def inspect(self, project: ProjectMetadata) -> RepositoryStatus:
        path = project.local_path
        warnings: list[str] = []

        if not path.is_dir():
            return RepositoryStatus(
                exists=False,
                is_git_repository=False,
                default_branch=project.default_branch,
                warnings=("La ruta local del proyecto no existe.",),
            )

        inside = self._run(path, "rev-parse", "--is-inside-work-tree")
        if inside != "true":
            return RepositoryStatus(
                exists=True,
                is_git_repository=False,
                default_branch=project.default_branch,
                warnings=("La ruta existe pero no es un repositorio Git.",),
            )

        current_branch = self._run(path, "branch", "--show-current") or None
        if current_branch is None:
            warnings.append("No hay rama activa (HEAD desacoplado o repositorio sin commits).")

        porcelain = self._run(path, "status", "--porcelain")
        is_clean = porcelain == "" if porcelain is not None else None
        if is_clean is None:
            warnings.append("No se ha podido determinar si el árbol de trabajo está limpio.")

        remote_matches = self._remote_matches(path, project, warnings)
        ahead, behind = self._ahead_behind(path, project, warnings)

        return RepositoryStatus(
            exists=True,
            is_git_repository=True,
            default_branch=project.default_branch,
            current_branch=current_branch,
            is_clean=is_clean,
            ahead=ahead,
            behind=behind,
            remote_matches_catalog=remote_matches,
            warnings=tuple(warnings),
        )

    def _remote_matches(
        self, path: Path, project: ProjectMetadata, warnings: list[str]
    ) -> bool | None:
        remote = self._run(path, "remote", "get-url", "origin")
        if remote is None:
            warnings.append("El repositorio no tiene remoto 'origin' configurado.")
            return None

        matches = remote == project.repository
        if not matches:
            # No se incluye la URL real en el warning: el catálogo ya la tiene y
            # la API no expone URLs de repositorio.
            warnings.append("El remoto 'origin' no coincide con el declarado en el catálogo.")
        return matches

    def _ahead_behind(
        self, path: Path, project: ProjectMetadata, warnings: list[str]
    ) -> tuple[int | None, int | None]:
        remote_ref = f"refs/remotes/origin/{project.default_branch}"

        # Se comprueba que la referencia ya exista en disco. Nunca se trae.
        if self._run(path, "rev-parse", "--verify", "--quiet", remote_ref) is None:
            warnings.append(
                f"No existe la referencia local '{remote_ref}'; "
                "no se puede calcular ahead/behind sin acceso a red."
            )
            return None, None

        salida = self._run(path, "rev-list", "--left-right", "--count", f"HEAD...{remote_ref}")
        if salida is None:
            warnings.append("No se ha podido calcular ahead/behind.")
            return None, None

        partes = salida.split()
        if len(partes) != 2 or not all(parte.isdigit() for parte in partes):
            warnings.append("La salida de ahead/behind no es interpretable.")
            return None, None

        return int(partes[0]), int(partes[1])

    def _run(self, path: Path, subcommand: str, *args: str) -> str | None:
        """Ejecuta un subcomando de git de solo lectura. None si falla."""
        if subcommand not in ALLOWED_SUBCOMMANDS:
            raise GitCommandNotAllowedError(
                f"El subcomando de git '{subcommand}' no está permitido: "
                "el inspector es de solo lectura."
            )

        try:
            resultado = subprocess.run(
                ["git", subcommand, *args],
                cwd=path,
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=_read_only_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning(
                "git_inspeccion_fallida",
                subcommand=subcommand,
                error=type(exc).__name__,
            )
            return None

        if resultado.returncode != 0:
            return None

        return resultado.stdout.strip()
