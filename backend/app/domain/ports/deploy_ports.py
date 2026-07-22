"""Puertos operativos del autodespliegue (ADR 0017).

El dominio describe **qué** pasos tiene un despliegue; estos puertos son las
manos que los ejecutan, siempre con `argv` fijo y sin shell. El caso de uso
`SelfDeploy` los orquesta y no sabe que detrás hay `git`, `uv`, `alembic`, `npm`,
`systemctl` ni HTTP: eso vive en infraestructura y se sustituye por dobles en los
tests.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum


class DeployCommand(StrEnum):
    """Comandos fijos del despliegue. Conjunto cerrado: no hay comando libre.

    Cada valor mapea a un `argv` concreto en el adaptador (ver
    `infrastructure/deploy`). `CHECKOUT` es el único que toma un argumento (el SHA
    al que revertir), y ese SHA sale de `CURRENT_COMMIT`, nunca del cliente.
    """

    CURRENT_COMMIT = "current_commit"
    FETCH = "fetch"
    CHANGED_FILES = "changed_files"
    PULL = "pull"
    UV_SYNC = "uv_sync"
    ALEMBIC_UPGRADE = "alembic_upgrade"
    NPM_BUILD = "npm_build"
    CHECKOUT = "checkout"


@dataclass(frozen=True, slots=True)
class DeployCommandResult:
    """Resultado de un paso: si fue bien y su salida **ya redactada y acotada**.

    `output` nunca lleva secretos ni la URL de la base de datos: se redacta antes
    de construir este objeto. Es seguro de guardar en el log del despliegue y de
    mostrar en la UI.
    """

    ok: bool
    output: str = ""


class DeployCommandRunner(ABC):
    @abstractmethod
    def run(self, command: DeployCommand, *, arg: str | None = None) -> DeployCommandResult:
        """Ejecuta un comando fijo del despliegue en el checkout de producción."""


class ServiceRestarter(ABC):
    @abstractmethod
    def restart(self) -> DeployCommandResult:
        """Reinicia los servicios de la fábrica (afa-backend, afa-frontend).

        Corre **fuera** del proceso del backend (unidad `afa-deploy.service`, ADR
        0017), así que reiniciar el backend no mata a quien llama.
        """


@dataclass(frozen=True, slots=True)
class HealthResult:
    ok: bool
    detail: str = ""


class HealthChecker(ABC):
    @abstractmethod
    def check(self) -> HealthResult:
        """Comprueba que la fábrica sirve: `/health` y `/api/v1/status`."""


class DeployTrigger(ABC):
    @abstractmethod
    def trigger(self, deploy_id: str) -> None:
        """Arranca el despliegue en un proceso aparte (unidad dedicada, ADR 0017).

        Devuelve en cuanto lo lanza: el despliegue reinicia el backend, así que no
        puede correr dentro de él. Un fallo al arrancar el proceso se traduce en
        un error que el caso de uso registra como despliegue fallido.
        """
