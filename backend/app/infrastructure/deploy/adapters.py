"""Adaptadores reales del autodespliegue (ADR 0017).

Cada uno traduce un puerto del dominio a un proceso concreto, siempre con `argv`
fijo y sin shell, y redacta la salida antes de devolverla. Corren en el proceso
de la unidad `afa-deploy.service` (fuera del backend), que es quien puede
reiniciar el backend sin matarse a sí mismo.

El privilegio es mínimo y explícito: los reinicios y el arranque del propio
proceso de despliegue pasan por `sudo` con reglas de sudoers que solo permiten
esos comandos exactos (ver `infra/afa-deploy.sudoers` y el ADR 0017). Todo lo
demás (git, uv, alembic, npm) corre como `aifactory`, sin privilegio.
"""

from __future__ import annotations

import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from app.core.logging import get_logger
from app.domain.ports.deploy_ports import (
    DeployCommand,
    DeployCommandResult,
    DeployCommandRunner,
    DeployTrigger,
    HealthChecker,
    HealthResult,
    ServiceRestarter,
)
from app.domain.services import output_safety

logger = get_logger(__name__)

#: Tope de la salida que se guarda por paso. Ya redactada; esto solo acota tamaño.
MAX_OUTPUT_CHARS = 4_000

COMMAND_TIMEOUT_SECONDS = 900  # `uv sync` y `npm run build` pueden tardar.
SYSTEMCTL_TIMEOUT_SECONDS = 120
HEALTH_TIMEOUT_SECONDS = 5


class SubprocessDeployCommandRunner(DeployCommandRunner):
    """Ejecuta los comandos fijos del despliegue con subprocess, sin shell.

    Cada comando recibe SOLO el entorno que necesita, igual que los ejecutores
    de la fábrica (`sandboxed_command_executor`, `claude_code_executor`): nunca
    el entorno completo del proceso, que en `afa-deploy.service` incluye todos
    los secretos de `infra/.env`. `npm run build` y `uv sync` ejecutan scripts
    de dependencias, y esos scripts no tienen por qué ver ninguna credencial.

    La única excepción es `alembic upgrade head`, que carga `Settings` (código
    propio, mismo nivel de confianza que este proceso) y por tanto recibe
    además `alembic_env` — las variables `AFA_*` —.
    """

    def __init__(
        self,
        *,
        repo_path: Path,
        backend_path: Path,
        frontend_path: Path,
        git_binary: str,
        uv_binary: str,
        npm_binary: str,
        default_branch: str,
        env: dict[str, str],
        alembic_env: dict[str, str] | None = None,
    ) -> None:
        self._repo = repo_path
        self._backend = backend_path
        self._frontend = frontend_path
        self._git = git_binary
        self._uv = uv_binary
        self._npm = npm_binary
        self._branch = default_branch
        self._env = env
        self._alembic_env = alembic_env or {}

    def run(self, command: DeployCommand, *, arg: str | None = None) -> DeployCommandResult:
        argv, cwd = self._resolve(command, arg)
        entorno = dict(self._env)
        if command is DeployCommand.ALEMBIC_UPGRADE:
            entorno.update(self._alembic_env)
        try:
            resultado = subprocess.run(  # noqa: S603 - argv fijo/validado, sin shell
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT_SECONDS,
                cwd=str(cwd),
                env=entorno,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning(
                "despliegue_comando_no_iniciado", command=command.value, error=type(exc).__name__
            )
            return DeployCommandResult(ok=False, output="No se pudo ejecutar el comando.")

        salida = output_safety.redact(f"{resultado.stdout}\n{resultado.stderr}".strip())[
            :MAX_OUTPUT_CHARS
        ]
        return DeployCommandResult(ok=resultado.returncode == 0, output=salida)

    def _resolve(self, command: DeployCommand, arg: str | None) -> tuple[list[str], Path]:
        origen = f"origin/{self._branch}"
        if command is DeployCommand.CURRENT_COMMIT:
            return [self._git, "-C", str(self._repo), "rev-parse", "--short", "HEAD"], self._repo
        if command is DeployCommand.FETCH:
            return [self._git, "-C", str(self._repo), "fetch", "origin", self._branch], self._repo
        if command is DeployCommand.CHANGED_FILES:
            return [
                self._git,
                "-C",
                str(self._repo),
                "diff",
                "--name-only",
                "HEAD",
                origen,
            ], self._repo
        if command is DeployCommand.PULL:
            return [self._git, "-C", str(self._repo), "merge", "--ff-only", origen], self._repo
        if command is DeployCommand.UV_SYNC:
            return [self._uv, "sync"], self._backend
        if command is DeployCommand.ALEMBIC_UPGRADE:
            return [self._uv, "run", "alembic", "upgrade", "head"], self._backend
        if command is DeployCommand.NPM_BUILD:
            return [self._npm, "run", "build"], self._frontend
        # CHECKOUT: reversión dura al commit anterior (restaura el checkout).
        return [self._git, "-C", str(self._repo), "reset", "--hard", arg or "HEAD"], self._repo


class SystemctlServiceRestarter(ServiceRestarter):
    """Reinicia afa-backend y afa-frontend vía `sudo systemctl`. Privilegio mínimo."""

    def __init__(self, *, sudo_binary: str, systemctl_binary: str, units: tuple[str, ...]) -> None:
        self._sudo = sudo_binary
        self._systemctl = systemctl_binary
        self._units = units

    def restart(self) -> DeployCommandResult:
        argv = [self._sudo, "-n", self._systemctl, "restart", *self._units]
        try:
            resultado = subprocess.run(  # noqa: S603 - argv fijo, sin shell
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=SYSTEMCTL_TIMEOUT_SECONDS,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("reinicio_no_iniciado", error=type(exc).__name__)
            return DeployCommandResult(ok=False, output="No se pudo reiniciar el servicio.")
        return DeployCommandResult(
            ok=resultado.returncode == 0,
            output=output_safety.redact(resultado.stderr.strip())[:MAX_OUTPUT_CHARS],
        )


class HttpHealthChecker(HealthChecker):
    """Comprueba `/health` y `/api/v1/status` por HTTP sobre 127.0.0.1.

    `/health` es público; a `/api/v1/status`, si hay `api_key`, se le manda la
    cabecera `X-API-Key` (a `/health` no le molesta). Todas las URLs son de
    loopback y fijas por configuración: no hay SSRF que valga.
    """

    def __init__(self, *, urls: tuple[str, ...], api_key: str | None = None) -> None:
        self._urls = urls
        self._api_key = api_key

    def check(self) -> HealthResult:
        for url in self._urls:
            headers = {"X-API-Key": self._api_key} if self._api_key else {}
            peticion = urllib.request.Request(url, headers=headers)  # noqa: S310 - URL fija de loopback
            try:
                with urllib.request.urlopen(peticion, timeout=HEALTH_TIMEOUT_SECONDS) as respuesta:  # noqa: S310
                    if respuesta.status != 200:
                        return HealthResult(ok=False, detail=f"{url}: HTTP {respuesta.status}")
            except (urllib.error.URLError, OSError, ValueError):
                return HealthResult(ok=False, detail=f"{url}: sin respuesta")
        return HealthResult(ok=True, detail="ok")


class SystemctlDeployTrigger(DeployTrigger):
    """Arranca la unidad de despliegue con `sudo systemctl start --no-block`.

    `--no-block` devuelve en cuanto encola el arranque: el backend no se queda
    esperando al despliegue (que además lo va a reiniciar).
    """

    def __init__(self, *, sudo_binary: str, systemctl_binary: str, unit: str) -> None:
        self._sudo = sudo_binary
        self._systemctl = systemctl_binary
        self._unit = unit

    def trigger(self, deploy_id: str) -> None:
        argv = [self._sudo, "-n", self._systemctl, "start", "--no-block", self._unit]
        resultado = subprocess.run(  # noqa: S603 - argv fijo, sin shell
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
            shell=False,
        )
        if resultado.returncode != 0:
            raise RuntimeError("No se pudo arrancar la unidad de despliegue.")
