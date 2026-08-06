"""Proveedor de GitHub real, vía GitHub CLI (`gh`).

Abre Pull Requests reales, con `gh pr create`, hablando con la API de GitHub
**desde el servidor**: el navegador nunca ve un token ni habla con la forja
(ver ADR 0011). Desde el ADR 0017 también **fusiona** (`gh pr merge`) y **cierra**
(`gh pr comment` + `gh pr close`) un Pull Request, pero solo cuando lo dispara la
aprobación —o el rechazo— explícita de un administrador desde la UI: la fábrica
ejecuta el clic de la persona, nunca decide por ella (ver ADR 0017).

### Sobre la credencial

**Ningún token pasa por el entorno de este proceso.** El entorno se construye
desde cero — nunca se copia el del servidor — y `HOME` apunta a
`delivery_gh_home`: ahí vive la sesión que deja `gh auth login`, preparada a
mano por un administrador **en el servidor**, igual que la sesión OAuth de
Claude Code (ADR 0010). Este módulo no ejecuta `gh auth login` y no conoce
ningún secreto; si la sesión no está preparada, `gh` termina con error y el
mensaje hacia fuera es genérico, sin detalle de la credencial.

### Sobre el repositorio

`repository` llega en formato SSH (`git@alias:owner/repo.git`, ver
`domain/entities/project_metadata.py`): el alias es del `~/.ssh/config` que usa
`git push`, no necesariamente `github.com`, y no significa nada para la API de
GitHub. Aquí solo se extrae `owner/repo`, que es lo único que entiende `gh
--repo`; el alias SSH no se usa ni se reenvía.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
from pathlib import Path

from app.core.logging import get_logger
from app.domain.ports.git_provider import GitProvider, PullRequest, RemoteRepository
from app.domain.ports.git_publisher import GitPublishError

logger = get_logger(__name__)

COMMAND_TIMEOUT_SECONDS = 30

HOME_MODE = 0o700

# git@alias:owner/repo.git -> owner/repo. La misma forma que valida
# `ProjectMetadata`, pero aquí solo interesan los dos grupos que entiende `gh`.
SSH_REPOSITORY = re.compile(r"^git@[^:]+:(?P<owner>[^/]+)/(?P<repo>.+?)(?:\.git)?$")

INVALID_REPOSITORY_MESSAGE = "El repositorio del proyecto no tiene un formato reconocible."
START_FAILURE_MESSAGE = (
    "No se ha podido hablar con GitHub. Comprueba con un administrador que la "
    "herramienta está instalada y su sesión preparada."
)
PULL_REQUEST_FAILED_MESSAGE = "No se ha podido abrir el Pull Request."
UNEXPECTED_OUTPUT_MESSAGE = "GitHub no ha devuelto un Pull Request reconocible."
CREATE_BRANCH_FAILED_MESSAGE = "No se ha podido crear la rama en el remoto."
CREATE_REPOSITORY_FAILED_MESSAGE = "No se ha podido crear el repositorio remoto."
MERGE_FAILED_MESSAGE = (
    "No se ha podido fusionar el Pull Request. Puede tener conflictos, checks en "
    "rojo o faltar permisos; revísalo en GitHub."
)
CLOSE_FAILED_MESSAGE = "No se ha podido cerrar el Pull Request."

#: Métodos de fusión que acepta `gh pr merge`. Un valor fuera de aquí no se
#: reenvía al binario: se rechaza antes de construir el argv.
MERGE_METHODS: dict[str, str] = {
    "merge": "--merge",
    "squash": "--squash",
    "rebase": "--rebase",
}


class GitHubCliProvider(GitProvider):
    """Abre Pull Requests con `gh`. `binary_path` y `home` salen de la
    configuración validada al arrancar (`delivery_gh_binary_path`,
    `delivery_gh_home`), nunca del entorno del proceso servidor.
    """

    name = "github"

    def __init__(self, *, binary_path: Path, home: Path, path: str) -> None:
        self._binary_path = binary_path
        self._home = home
        self._path = path

    # --- Puerto ---------------------------------------------------------

    async def create_repository(
        self, owner: str, name: str, *, private: bool, description: str
    ) -> RemoteRepository:
        """Crea un repositorio remoto vacío con `gh repo create`.

        Sin `--source`, `--clone` ni `--push`: no toca ningún directorio local,
        no hace `git init` y no sube nada. Es una operación puramente de forja,
        distinta de publicar (ver `domain/ports/git_publisher.py`).
        """
        visibilidad = "--private" if private else "--public"
        argumentos = ["repo", "create", f"{owner}/{name}", visibilidad]
        if description:
            argumentos += ["--description", description]

        salida = await self._run(*argumentos)
        if salida is None or not salida.strip():
            raise GitPublishError(CREATE_REPOSITORY_FAILED_MESSAGE)

        url = salida.strip().splitlines()[-1].strip()
        logger.info("repositorio_remoto_creado", owner=owner, name=name, private=private)
        return RemoteRepository(owner=owner, name=name, url=url, private=private)

    async def create_branch(self, repository: str, branch: str, base: str) -> None:
        """Crea `refs/heads/<branch>` en el remoto, apuntando al mismo commit que `base`.

        No es el camino habitual de la plataforma: `LocalGitPublisher.push_branch`
        ya crea la rama remota al subirla. Este método existe para completar el
        contrato del puerto con una operación real de la API, no simulada.
        """
        owner_repo = self._owner_repo(repository)
        sha = await self._run(
            "api",
            f"repos/{owner_repo}/git/ref/heads/{base}",
            "--jq",
            ".object.sha",
        )
        if not sha:
            raise GitPublishError(CREATE_BRANCH_FAILED_MESSAGE)

        resultado = await self._run(
            "api",
            f"repos/{owner_repo}/git/refs",
            "-f",
            f"ref=refs/heads/{branch}",
            "-f",
            f"sha={sha}",
        )
        if resultado is None:
            raise GitPublishError(CREATE_BRANCH_FAILED_MESSAGE)

        logger.info("rama_creada_en_remoto", branch=branch)

    async def open_pull_request(
        self,
        repository: str,
        *,
        branch: str,
        base: str,
        title: str,
        body: str,
    ) -> PullRequest:
        owner_repo = self._owner_repo(repository)

        salida = await self._run(
            "pr",
            "create",
            "--repo",
            owner_repo,
            "--head",
            branch,
            "--base",
            base,
            "--title",
            title,
            "--body",
            body,
        )
        if salida is None:
            raise GitPublishError(PULL_REQUEST_FAILED_MESSAGE)

        pull_request = self._parse_pull_request(salida, title=title, branch=branch)
        logger.info("pull_request_abierto", branch=branch, number=pull_request.number)
        return pull_request

    async def merge_pull_request(self, repository: str, *, number: int, method: str) -> None:
        owner_repo = self._owner_repo(repository)
        flag = MERGE_METHODS.get(method)
        if flag is None:
            raise GitPublishError(MERGE_FAILED_MESSAGE)
        resultado = await self._run("pr", "merge", str(number), "--repo", owner_repo, flag)
        if resultado is None:
            raise GitPublishError(MERGE_FAILED_MESSAGE)
        logger.info("pull_request_fusionado", number=number, method=method)

    async def close_pull_request(self, repository: str, *, number: int, comment: str) -> None:
        owner_repo = self._owner_repo(repository)
        # El motivo va como comentario ANTES de cerrar, para que quede en el hilo
        # aunque el cierre falle a medias.
        await self._run("pr", "comment", str(number), "--repo", owner_repo, "--body", comment)
        resultado = await self._run("pr", "close", str(number), "--repo", owner_repo)
        if resultado is None:
            raise GitPublishError(CLOSE_FAILED_MESSAGE)
        logger.info("pull_request_cerrado", number=number)

    # --- Interno ----------------------------------------------------------

    @staticmethod
    def _owner_repo(repository: str) -> str:
        coincidencia = SSH_REPOSITORY.match(repository)
        if coincidencia is None:
            raise GitPublishError(INVALID_REPOSITORY_MESSAGE)
        return f"{coincidencia.group('owner')}/{coincidencia.group('repo')}"

    @staticmethod
    def _parse_pull_request(salida: str, *, title: str, branch: str) -> PullRequest:
        """`gh pr create` imprime la URL del Pull Request en su última línea."""
        lineas = [linea.strip() for linea in salida.splitlines() if linea.strip()]
        if not lineas:
            raise GitPublishError(UNEXPECTED_OUTPUT_MESSAGE)

        url = lineas[-1]
        coincidencia = re.search(r"/pull/(\d+)/?$", url)
        if coincidencia is None:
            raise GitPublishError(UNEXPECTED_OUTPUT_MESSAGE)

        return PullRequest(number=int(coincidencia.group(1)), url=url, title=title, branch=branch)

    def _env(self) -> dict[str, str]:
        """Entorno mínimo, construido desde cero. Ningún token pasa por aquí."""
        self._home.mkdir(parents=True, exist_ok=True, mode=HOME_MODE)
        return {
            "HOME": str(self._home),
            "PATH": self._path,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "NO_COLOR": "1",
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }

    async def _run(self, *argv: str) -> str | None:
        try:
            resultado = await asyncio.to_thread(
                subprocess.run,  # noqa: S603 - argv de constantes/validado, sin shell
                [str(self._binary_path), *argv],
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                env=self._env(),
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("gh_no_iniciado", subcommand=argv[0], error=type(exc).__name__)
            raise GitPublishError(START_FAILURE_MESSAGE) from None

        if resultado.returncode != 0:
            logger.warning(
                "gh_error",
                subcommand=argv[0],
                returncode=resultado.returncode,
                stderr=resultado.stderr.strip()[:500],
            )
            return None

        return resultado.stdout.strip()
