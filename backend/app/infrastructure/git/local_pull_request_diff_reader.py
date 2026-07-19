"""Diff de un Pull Request para la revisión automática (IA). LOCAL, SIN RED.

Adaptador propio, con su propia lista blanca de UNA sola forma —`git diff`—,
por el mismo motivo que `LocalWorkspaceChangeInspector` no amplía
`LocalWorkspaceGit` (ver `local_workspace_change_inspector.py`, ADR 0007,
ADR 0010): ampliar un adaptador existente le daría una capacidad nueva sin que
se notara al leerlo.

Corre en el mismo worktree que ya preparó la Entrega, **después** de que el
Pull Request se abriera con éxito: `base_branch` y `branch` son ya ramas
locales resueltas —la base existe en el repositorio, la entregada se acaba de
subir—, así que no hace falta salir a la red.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.pr_review import MAX_CHANGED_FILES, MAX_DIFF_CHARS
from app.domain.ports.pr_diff_reader import PullRequestDiff, PullRequestDiffReader

logger = get_logger(__name__)

COMMAND_TIMEOUT_SECONDS = 30


def _local_only_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    # Cualquier intento de salir por SSH falla en lugar de conectarse.
    env["GIT_SSH_COMMAND"] = "false"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


class LocalPullRequestDiffReader(PullRequestDiffReader):
    def diff(
        self, *, workspace_path: Path, base_branch: str, branch: str
    ) -> PullRequestDiff | None:
        rango = f"{base_branch}...{branch}"

        nombres = self._run(workspace_path, "--name-only", rango)
        if nombres is None:
            return None

        texto = self._run(workspace_path, rango)
        if texto is None:
            return None

        rutas = tuple(linea.strip() for linea in nombres.splitlines() if linea.strip())
        return PullRequestDiff(
            changed_files=rutas[:MAX_CHANGED_FILES],
            diff=texto[:MAX_DIFF_CHARS],
        )

    # --- Interno ------------------------------------------------------------

    def _run(self, cwd: Path, *diff_args: str) -> str | None:
        """Ejecuta `git diff <diff_args>`. None si falla. Nunca otro subcomando."""
        try:
            resultado = subprocess.run(  # noqa: S603 - argv de constantes, sin shell
                ["git", "diff", *diff_args],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=_local_only_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("git_diff_pr_fallido", error=type(exc).__name__)
            return None

        if resultado.returncode != 0:
            # El stderr se queda aquí: puede contener rutas absolutas.
            logger.warning("git_diff_pr_error", returncode=resultado.returncode)
            return None

        return resultado.stdout
