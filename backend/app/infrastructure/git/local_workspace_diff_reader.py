"""Lectura del diff de trabajo de un workspace. LOCAL, SIN RED, SOLO LECTURA.

Adaptador propio, con su **propia lista blanca de dos formas** (`diff`, `status`),
en lugar de ampliar la de ningún otro lector de git (ver
`local_workspace_change_inspector.py` y el ADR 0010). Devuelve el texto del diff
del árbol de trabajo —lo que el developer dejó sin confirmar— para que seguridad
y el revisor puedan mirar el cambio real antes de que exista ningún commit.

Lo que hace, y nada más:

- `git diff` para el texto de los cambios sobre ficheros ya seguidos,
- `git status --porcelain` para conocer todas las rutas tocadas (incluidos los
  ficheros nuevos, que `git diff` no muestra).

Lo que **no** hace, y no puede: `add`, `commit`, `push`, `checkout`, `reset`,
`clean`, ni ninguna otra escritura. El índice del workspace queda intacto.

### Limitación asumida (heredada del ADR 0010)

`git diff` del árbol de trabajo no muestra el **contenido** de los ficheros sin
seguimiento: mostrarlo exigiría un `git add`, que escribe en el índice y está
prohibido. Los ficheros nuevos se añaden al diff como una nota con su ruta —para
que seguridad sepa que existen—, pero su contenido no viaja. Es preferible a
escribir en el índice del workspace.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.core.logging import get_logger
from app.domain.ports.workspace_diff_reader import WorkspaceDiff, WorkspaceDiffReader

logger = get_logger(__name__)

#: Formas de comando admitidas. Dos, ambas de lectura.
ALLOWED_COMMANDS: frozenset[tuple[str, ...]] = frozenset({("diff",), ("status",)})

#: Explícito para que se lea de un vistazo qué NO puede hacer este adaptador.
FORBIDDEN_SUBCOMMANDS = frozenset(
    {
        "add",
        "commit",
        "push",
        "pull",
        "fetch",
        "clone",
        "remote",
        "checkout",
        "switch",
        "merge",
        "rebase",
        "reset",
        "clean",
        "worktree",
        "submodule",
        "stash",
    }
)

COMMAND_TIMEOUT_SECONDS = 30

#: Tope de bytes del texto del diff que se leen. Un diff enorme no aporta más a
#: seguridad de lo que ya dice su tamaño, y `role_agent_rules` lo recorta de nuevo
#: antes de enviarlo al modelo. Evita traerse cientos de megabytes al backend.
MAX_DIFF_BYTES = 1_000_000


class GitCommandNotAllowedError(RuntimeError):
    """Se ha intentado invocar una forma de comando fuera de la lista permitida."""


def _local_only_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    env["GIT_SSH_COMMAND"] = "false"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


class LocalWorkspaceDiffReader(WorkspaceDiffReader):
    def diff(self, workspace_path: Path) -> WorkspaceDiff | None:
        estado = self._run(workspace_path, "status", "--porcelain")
        if estado is None:
            # No saber es un dato legítimo: quien llama decide (seguridad lo trata
            # con cautela, no como visto bueno).
            return None

        rutas, sin_seguimiento = _classify(estado)

        texto = self._run(workspace_path, "diff") or ""
        if len(texto.encode("utf-8", errors="ignore")) > MAX_DIFF_BYTES:
            texto = texto.encode("utf-8", errors="ignore")[:MAX_DIFF_BYTES].decode(
                "utf-8", errors="ignore"
            )

        # Los ficheros nuevos no aparecen en `git diff` (no están seguidos). Se
        # añaden como nota por su ruta: seguridad debe saber que existen, aunque
        # su contenido no se muestre sin escribir en el índice (ADR 0010).
        if sin_seguimiento:
            nota = "\n".join(
                f"# fichero nuevo (contenido no mostrado): {r}" for r in sin_seguimiento
            )
            texto = f"{texto}\n{nota}\n" if texto.strip() else f"{nota}\n"

        return WorkspaceDiff(diff=texto, changed_files=tuple(rutas))

    # --- Interno ------------------------------------------------------------

    def _validate(self, argv: tuple[str, ...]) -> None:
        if not argv:
            raise GitCommandNotAllowedError("No se ha indicado ningún subcomando de git.")
        if argv[0] in FORBIDDEN_SUBCOMMANDS:
            raise GitCommandNotAllowedError(
                f"El subcomando de git '{argv[0]}' está prohibido en el lector de diff."
            )
        if (argv[0],) not in ALLOWED_COMMANDS:
            raise GitCommandNotAllowedError(
                f"La forma de comando git '{argv[0]}' no está permitida."
            )

    def _run(self, cwd: Path, *argv: str) -> str | None:
        self._validate(argv)
        try:
            resultado = subprocess.run(  # noqa: S603 - argv de constantes, sin shell
                ["git", *argv],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=_local_only_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("git_diff_fallido", subcommand=argv[0], error=type(exc).__name__)
            return None

        if resultado.returncode != 0:
            # El stderr se queda aquí: puede contener rutas absolutas.
            logger.warning("git_diff_error", subcommand=argv[0], returncode=resultado.returncode)
            return None

        return resultado.stdout


def _classify(salida: str) -> tuple[list[str], list[str]]:
    """De `git status --porcelain`: (todas las rutas, rutas sin seguimiento)."""
    rutas: list[str] = []
    sin_seguimiento: list[str] = []

    for linea in salida.splitlines():
        if len(linea) < 4:
            continue
        estado = linea[:2]
        ruta = linea[3:].strip()
        if " -> " in ruta:
            ruta = ruta.split(" -> ", 1)[1]
        ruta = ruta.strip('"')
        if not ruta:
            continue
        rutas.append(ruta)
        if estado == "??":
            sin_seguimiento.append(ruta)

    return sorted(rutas), sorted(sin_seguimiento)
