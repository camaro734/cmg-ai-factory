"""Medición de los cambios de un workspace. LOCAL, SIN RED, SOLO LECTURA.

Adaptador propio, con su **propia lista blanca de dos formas**, en lugar de
ampliar la de `LocalWorkspaceGit`. Aquel escribe —crea ramas y worktrees— y un
test fija su lista exactamente en `{worktree, rev-parse, status, branch}`;
añadirle `diff` le daría capacidad nueva sin que se notara al leerlo. Es el mismo
razonamiento con el que el ADR 0007 decidió no ampliar el
`LocalRepositoryInspector` (ver ADR 0010).

Lo que hace, y nada más:

- `git status --porcelain` para clasificar ficheros,
- `git diff --numstat` para contar líneas.

Lo que **no** hace, y no puede: `add`, `commit`, `push`, `checkout`, `reset`,
`clean`, ni ninguna otra escritura. El índice del workspace queda intacto.

### Por qué las líneas de los ficheros nuevos no se cuentan

`git diff --numstat` no ve un fichero sin seguimiento. Contarlo exigiría
`git add`, que está prohibido en v1 porque escribiría en el índice del workspace.
Los ficheros nuevos aparecen en el recuento de creados y con su ruta, pero sus
líneas no suman. Es preferible a tocar el índice.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.agent_run import MAX_CHANGED_PATHS, WorkspaceChanges
from app.domain.ports.workspace_change_inspector import WorkspaceChangeInspector

logger = get_logger(__name__)

#: Formas de comando admitidas. Dos, ambas de lectura.
ALLOWED_COMMANDS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("status",),
        ("diff",),
    }
)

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


class LocalWorkspaceChangeInspector(WorkspaceChangeInspector):
    def changes_in(self, workspace_path: Path) -> WorkspaceChanges | None:
        estado = self._run(workspace_path, "status", "--porcelain")
        if estado is None:
            # No saber es un dato legítimo: quien llama lo convierte en un aviso,
            # no en la pérdida del resultado entero.
            return None

        creados, modificados, borrados, rutas = _classify(estado)

        # `--numstat` sobre lo ya seguido. Los ficheros nuevos no aparecen aquí,
        # y contarlos exigiría escribir en el índice.
        numstat = self._run(workspace_path, "diff", "--numstat")
        añadidas, quitadas = _count_lines(numstat) if numstat is not None else (0, 0)

        recortadas = len(rutas) > MAX_CHANGED_PATHS
        return WorkspaceChanges(
            files_modified=modificados,
            files_created=creados,
            files_deleted=borrados,
            lines_added=añadidas,
            lines_removed=quitadas,
            paths=tuple(rutas[:MAX_CHANGED_PATHS]),
            paths_truncated=recortadas,
        )

    # --- Interno ------------------------------------------------------------

    def _validate(self, argv: tuple[str, ...]) -> None:
        if not argv:
            raise GitCommandNotAllowedError("No se ha indicado ningún subcomando de git.")

        if argv[0] in FORBIDDEN_SUBCOMMANDS:
            raise GitCommandNotAllowedError(
                f"El subcomando de git '{argv[0]}' está prohibido en el inspector de cambios."
            )

        if (argv[0],) not in ALLOWED_COMMANDS:
            raise GitCommandNotAllowedError(
                f"La forma de comando git '{argv[0]}' no está permitida."
            )

    def _run(self, cwd: Path, *argv: str) -> str | None:
        """Ejecuta un comando git permitido. None si falla."""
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
            logger.warning("git_cambios_fallido", subcommand=argv[0], error=type(exc).__name__)
            return None

        if resultado.returncode != 0:
            # El stderr se queda aquí: puede contener rutas absolutas.
            logger.warning(
                "git_cambios_error",
                subcommand=argv[0],
                returncode=resultado.returncode,
            )
            return None

        return resultado.stdout


def _classify(salida: str) -> tuple[int, int, int, list[str]]:
    """Interpreta `git status --porcelain`: creados, modificados, borrados, rutas.

    El formato es `XY <ruta>`, donde X es el índice e Y el árbol de trabajo, y
    `??` significa sin seguimiento. Como el agente no hace `git add`, casi todo
    llega como `??` (nuevo) o ` M` (modificado).
    """
    creados = modificados = borrados = 0
    rutas: list[str] = []

    for linea in salida.splitlines():
        if len(linea) < 4:
            continue

        estado = linea[:2]
        ruta = linea[3:].strip()

        # Un renombrado se reporta como `origen -> destino`. Se registra el
        # destino: es el fichero que existe ahora.
        if " -> " in ruta:
            ruta = ruta.split(" -> ", 1)[1]

        # git entrecomilla las rutas con caracteres especiales. Las comillas no
        # forman parte del nombre y confundirían a la invariante de rutas.
        ruta = ruta.strip('"')

        if not ruta:
            continue

        if estado == "??":
            creados += 1
        elif "D" in estado:
            borrados += 1
        elif "A" in estado:
            creados += 1
        else:
            modificados += 1

        rutas.append(ruta)

    return creados, modificados, borrados, sorted(rutas)


def _count_lines(numstat: str) -> tuple[int, int]:
    """Suma las columnas de `git diff --numstat`.

    Un fichero binario se reporta como `-\t-\t<ruta>`: no tiene líneas que
    contar, y se omite en lugar de romper la suma.
    """
    añadidas = quitadas = 0

    for linea in numstat.splitlines():
        partes = linea.split("\t")
        if len(partes) < 3:
            continue
        if partes[0] == "-" or partes[1] == "-":
            continue
        try:
            añadidas += int(partes[0])
            quitadas += int(partes[1])
        except ValueError:
            continue

    return añadidas, quitadas
