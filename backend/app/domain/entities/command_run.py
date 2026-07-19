"""Entidades del Command Runner.

Una *ejecución de comando* es una invocación de uno de los comandos **declarados
en el catálogo** dentro de un workspace gestionado por la fábrica. Nunca un
comando libre, nunca una cadena de shell (ver ADR 0009).

Lo que este registro **no** contiene, a propósito:

- rutas absolutas: ni la del workspace, ni la del repositorio, ni ninguna otra,
- variables de entorno, ni sus nombres ni sus valores,
- la salida completa del proceso: solo un resumen acotado y redactado,
- el `stderr` crudo, que es justo donde git y las herramientas escupen rutas.

`CommandOutput` codifica el límite como **invariante**, no como una comprobación
que alguien pueda saltarse: un `CommandRunRecord` con más de 8 KiB por flujo, o
con una ruta absoluta reconocible, no se puede construir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.entities.project_command import CommandName
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError

# run--<comando>--<sha256 del run_request_id, 12 hex>
#
# Sin puntos ni barras: el identificador llega por URL y da nombre a un fichero
# del registro, así que no debe poder expresar una travesía de rutas.
COMMAND_RUN_ID_PATTERN = re.compile(r"^run--[a-z0-9][a-z0-9\-]*--[0-9a-f]{12}$")

#: Máximo por flujo en el registro y en la API. Ocho kilobytes dan de sobra para
#: ver qué falló y no convierten el registro en un almacén de logs.
MAX_STREAM_BYTES = 8 * 1024

#: Prefijos de ruta que no pueden aparecer en una salida guardada. La redacción
#: los sustituye antes (ver `domain/services/output_safety.py`); esto es la red
#: que comprueba que ningún otro camino construye un registro con rutas dentro.
FORBIDDEN_PATH_PREFIXES: tuple[str, ...] = (
    "/opt/",
    "/home/",
    "/root/",
    "/etc/",
    "/var/",
    "/srv/",
    "/usr/",
)


class CommandRunStatus(StrEnum):
    """Estados alcanzables en v1.

    No existen `pending` ni `cancelled`: sin cola no hay nada esperando, y sin
    ejecución en segundo plano no hay nada que cancelar. Un estado que no se
    puede alcanzar es un estado que miente sobre lo que el sistema sabe hacer
    (mismo criterio que el ADR 0008 con `blocked`).
    """

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


TERMINAL_STATUSES: frozenset[CommandRunStatus] = frozenset(
    {
        CommandRunStatus.SUCCEEDED,
        CommandRunStatus.FAILED,
        CommandRunStatus.TIMED_OUT,
    }
)


@dataclass(frozen=True, slots=True)
class CommandRunId:
    value: str

    def __post_init__(self) -> None:
        if not COMMAND_RUN_ID_PATTERN.match(self.value):
            raise DomainValidationError(
                "El identificador de ejecución de comando no tiene un formato válido."
            )

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class CommandOutput:
    """Salida resumida y segura. El límite es una invariante, no un consejo."""

    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False

    def __post_init__(self) -> None:
        for nombre, flujo in (("stdout", self.stdout), ("stderr", self.stderr)):
            if len(flujo.encode("utf-8")) > MAX_STREAM_BYTES:
                raise DomainValidationError(
                    f"El {nombre} guardado supera el límite de {MAX_STREAM_BYTES} bytes."
                )
            for prefijo in FORBIDDEN_PATH_PREFIXES:
                if prefijo in flujo:
                    # El mensaje no repite el fragmento: contendría la ruta.
                    raise DomainValidationError(
                        f"El {nombre} guardado contiene rutas absolutas sin redactar."
                    )


@dataclass(frozen=True, slots=True)
class CommandRunRecord:
    """Lo que la fábrica guarda de una ejecución de comando. Nunca contiene secretos."""

    run_id: CommandRunId
    run_request_id: str
    execution_id: str
    workspace_id: WorkspaceId
    project_key: ProjectKey
    command_name: CommandName
    status: CommandRunStatus
    timeout_seconds: int
    started_at: datetime
    requested_by: str
    finished_at: datetime | None = None
    exit_code: int | None = None
    duration_ms: int | None = None
    output: CommandOutput = CommandOutput()

    def __post_init__(self) -> None:
        if not self.run_request_id.strip():
            raise DomainValidationError("La ejecución de comando necesita un run_request_id.")
        if not self.execution_id.strip():
            raise DomainValidationError("La ejecución de comando necesita su execution_id.")
        if not self.requested_by.strip():
            raise DomainValidationError("La ejecución de comando debe registrar quién la pidió.")
        if self.timeout_seconds <= 0:
            raise DomainValidationError("El timeout debe ser positivo.")

        en_curso = self.status is CommandRunStatus.RUNNING

        if en_curso and (
            self.finished_at is not None
            or self.exit_code is not None
            or self.duration_ms is not None
        ):
            raise DomainValidationError(
                "Una ejecución de comando en curso no puede tener fin, código "
                "de salida ni duración."
            )

        if not en_curso and (self.finished_at is None or self.duration_ms is None):
            raise DomainValidationError(
                "Una ejecución de comando terminada debe registrar cuándo acabó y cuánto duró."
            )

        if self.duration_ms is not None and self.duration_ms < 0:
            raise DomainValidationError("La duración no puede ser negativa.")

        # 'succeeded' significa exactamente lo que significa en un shell: 0.
        if self.status is CommandRunStatus.SUCCEEDED and self.exit_code != 0:
            raise DomainValidationError("Una ejecución 'succeeded' debe tener código de salida 0.")

        if self.status is CommandRunStatus.FAILED and self.exit_code == 0:
            raise DomainValidationError("Una ejecución 'failed' no puede tener código de salida 0.")

        # Un proceso que se mata por timeout no devuelve un código propio: el que
        # daría el sistema es el de la señal, y guardarlo haría creer que el
        # comando terminó por su cuenta.
        if self.status is CommandRunStatus.TIMED_OUT and self.exit_code is not None:
            raise DomainValidationError(
                "Una ejecución 'timed_out' no tiene código de salida: se interrumpió."
            )
