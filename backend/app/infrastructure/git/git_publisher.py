"""Publicación real de una rama `ai/*`: `git add` + `commit` + `push`.

Es el **único** adaptador de la plataforma que hace `commit` y que sale a la
red por `git push` (ver `domain/ports/git_publisher.py`). Cuatro defensas, en
capas, ninguna sustituye a las demás:

1. `commit_all` exige que `workspace_path` caiga bajo una de las raíces donde
   escriben los agentes (`AGENT_WRITABLE_ROOTS`, ver `core/config.py`): nunca
   confirma cambios fuera de un workspace gestionado.
2. Tanto `commit_all` como `push_branch` rechazan cualquier rama que no sea
   `ai/*` con `is_publishable_branch` — la misma función que usa el caso de
   uso, para que no dependa de una sola capa. No hay forma de que este
   adaptador confirme o suba a `main` ni a ninguna otra rama principal.
3. `commit_all` comprueba además que la rama **actual** del workspace coincida
   con la que se pretende publicar: un workspace en otra rama no se toca.
4. Sin sobrescritura forzada en ningún punto: publicar no reescribe el remoto.

### Sobre las credenciales

Ninguna credencial pasa por el entorno de este proceso. El entorno del
publicador se construye desde cero — nunca se copia el del servidor — y
`HOME` apunta a `delivery_git_home`: ahí viven `~/.gitconfig` (identidad del
autor de los commits) y `~/.ssh` (la clave de despliegue y su
`known_hosts`), preparados a mano por un administrador **en el servidor**,
igual que la sesión OAuth de Claude Code (ADR 0010). Este módulo no copia
nada desde el `HOME` del usuario que arranca el proceso.

Al confirmar no hace falta red, así que `GIT_SSH_COMMAND=false` bloquea
cualquier intento de conectarse. Al subir sí hace falta, así que solo ahí se
permite invocar `ssh` de verdad — con `BatchMode=yes`, para que una clave sin
preparar falle rápido en vez de quedarse esperando una contraseña.

### Sobre el remoto

Nunca se añade ni se reescribe ningún remoto: `push_branch` reutiliza el que
ya esté configurado como `origin` en el repositorio (`git remote get-url
origin`), y si no existe, falla sin tocar nada.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from app.core import config
from app.core.logging import get_logger
from app.domain.ports.git_publisher import GitPublisher, GitPublishError, is_publishable_branch

logger = get_logger(__name__)

COMMIT_TIMEOUT_SECONDS = 30
PUSH_TIMEOUT_SECONDS = 60

HOME_MODE = 0o700

NOT_PUBLISHABLE_MESSAGE = "Solo se publican ramas 'ai/*'; nunca la rama principal."
OUTSIDE_MANAGED_AREA_MESSAGE = "El workspace no está en un área gestionada por la fábrica."
WRONG_BRANCH_MESSAGE = "El workspace no está en la rama que se pretende publicar."
NOTHING_TO_COMMIT_MESSAGE = "No hay cambios en el workspace: no hay nada que confirmar."
COMMIT_FAILED_MESSAGE = "No se ha podido confirmar el cambio en el workspace."
NO_REMOTE_MESSAGE = "El repositorio no tiene un remoto 'origin' configurado."
PUSH_FAILED_MESSAGE = "No se ha podido subir la rama al remoto."


class LocalGitPublisher(GitPublisher):
    """`git add`/`commit`/`push` reales, confinados al workspace y a `ai/*`.

    `home` y `path` vienen de la configuración validada al arrancar
    (`delivery_git_home`, `delivery_git_runner_path`), nunca del entorno del
    proceso servidor.
    """

    name = "git-publisher"

    def __init__(self, *, home: Path, path: str) -> None:
        self._home = home
        self._path = path

    # --- Puerto ---------------------------------------------------------

    def commit_all(self, *, workspace_path: Path, branch: str, message: str) -> str:
        if not is_publishable_branch(branch):
            raise GitPublishError(NOT_PUBLISHABLE_MESSAGE)
        self._require_managed(workspace_path)

        actual = self._run(workspace_path, self._offline_env(), "branch", "--show-current")
        if actual is None or actual.strip() != branch:
            raise GitPublishError(WRONG_BRANCH_MESSAGE)

        estado = self._run(workspace_path, self._offline_env(), "status", "--porcelain")
        if not estado:
            raise GitPublishError(NOTHING_TO_COMMIT_MESSAGE)

        if self._run(workspace_path, self._offline_env(), "add", "-A") is None:
            raise GitPublishError(COMMIT_FAILED_MESSAGE)

        # El mensaje va tal cual, como un único argumento de `argv`: no hay
        # shell que lo reinterprete y a `git commit -m` le da igual que
        # empiece por '-' o tenga varias líneas.
        if self._run(workspace_path, self._offline_env(), "commit", "-m", message) is None:
            raise GitPublishError(COMMIT_FAILED_MESSAGE)

        hash_corto = self._run(workspace_path, self._offline_env(), "rev-parse", "--short", "HEAD")
        if not hash_corto:
            raise GitPublishError(COMMIT_FAILED_MESSAGE)

        logger.info("commit_publicado", branch=branch)
        return hash_corto

    def push_branch(self, *, repository: Path, branch: str) -> None:
        if not is_publishable_branch(branch):
            raise GitPublishError(NOT_PUBLISHABLE_MESSAGE)

        # Se reutiliza el remoto ya configurado: nunca se añade ni se reescribe.
        remoto = self._run(repository, self._offline_env(), "remote", "get-url", "origin")
        if remoto is None:
            raise GitPublishError(NO_REMOTE_MESSAGE)

        if self._run(repository, self._push_env(), "push", "origin", branch) is None:
            raise GitPublishError(PUSH_FAILED_MESSAGE)

        logger.info("rama_publicada", branch=branch)

    # --- Interno ----------------------------------------------------------

    def _require_managed(self, workspace_path: Path) -> None:
        if not workspace_path.is_absolute():
            raise GitPublishError(OUTSIDE_MANAGED_AREA_MESSAGE)

        resuelto = workspace_path.resolve(strict=False)
        if not any(resuelto.is_relative_to(raiz) for raiz in config.AGENT_WRITABLE_ROOTS):
            raise GitPublishError(OUTSIDE_MANAGED_AREA_MESSAGE)

    def _offline_env(self) -> dict[str, str]:
        """Entorno mínimo, sin red. Vale para `status`, `add`, `commit`, `remote`."""
        self._home.mkdir(parents=True, exist_ok=True, mode=HOME_MODE)
        return {
            "HOME": str(self._home),
            "PATH": self._path,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "GIT_SSH_COMMAND": "false",
            "GIT_OPTIONAL_LOCKS": "0",
        }

    def _push_env(self) -> dict[str, str]:
        """El único punto donde se permite salir por SSH de verdad.

        `BatchMode=yes` hace que una clave sin preparar o un `known_hosts` sin
        la huella del servidor fallen al momento, en vez de quedarse esperando
        una contraseña o una confirmación interactiva que nunca llegará.
        """
        entorno = self._offline_env()
        entorno["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
        return entorno

    def _run(self, cwd: Path, env: dict[str, str], *argv: str) -> str | None:
        timeout = PUSH_TIMEOUT_SECONDS if argv[0] == "push" else COMMIT_TIMEOUT_SECONDS
        try:
            resultado = subprocess.run(  # noqa: S603 - argv de constantes/validado, sin shell
                ["git", *argv],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
                env=env,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("git_publicacion_fallida", subcommand=argv[0], error=type(exc).__name__)
            return None

        if resultado.returncode != 0:
            # El stderr se queda en el log del servidor: nunca en la excepción
            # que ve el cliente.
            logger.warning(
                "git_publicacion_error",
                subcommand=argv[0],
                returncode=resultado.returncode,
                stderr=resultado.stderr.strip()[:500],
            )
            return None

        return resultado.stdout.strip()
