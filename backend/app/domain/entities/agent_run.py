"""Entidades del Claude Code Adapter.

Una *ejecución de agente* es una invocación de Claude Code dentro del workspace
de una ejecución en estado `prepared` (ver ADR 0010). Nunca en el repositorio
principal, nunca con un `argv` o una ruta que venga del cliente.

Lo que este registro **no** contiene, a propósito:

- la descripción de la tarea: solo el digest del prompt y su longitud,
- el prompt completo, que la incrusta,
- el `argv` ejecutado ni las variables de entorno,
- rutas absolutas: las rutas de los cambios son **relativas** al workspace,
- la salida completa del proceso: solo un resumen acotado y redactado,
- el diff: solo su recuento.

`WorkspaceChanges` codifica como **invariante** que ninguna ruta registrada sea
absoluta ni pueda escapar del workspace, igual que `CommandOutput` codifica el
límite de tamaño: no es una comprobación que alguien pueda saltarse por otra vía.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.entities.command_run import (
    FORBIDDEN_PATH_PREFIXES,
    CommandOutput,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError

# arun--claude--<sha256 del agent_run_request_id, 12 hex>
#
# Sin puntos ni barras: el identificador llega por URL y da nombre a un fichero
# del registro, así que no debe poder expresar una travesía de rutas.
AGENT_RUN_ID_PATTERN = re.compile(r"^arun--[a-z0-9][a-z0-9\-]*--[0-9a-f]{12}$")

#: Máximo de rutas que se guardan en el resumen de cambios. Un agente que toque
#: más ficheros que esto es en sí mismo una señal para revisar a mano; el
#: recuento sigue siendo exacto aunque la lista se recorte.
MAX_CHANGED_PATHS = 200

#: Longitud máxima de una ruta relativa registrada. Evita que un nombre de
#: fichero absurdamente largo infle el registro.
MAX_PATH_LENGTH = 512


class AgentRunStatus(StrEnum):
    """Estados alcanzables en v1.

    Los mismos cuatro del Command Runner y por el mismo motivo: sin cola no hay
    nada esperando, y sin ejecución en segundo plano no hay nada que cancelar.
    Un estado que no se puede alcanzar es un estado que miente sobre lo que el
    sistema sabe hacer.
    """

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


TERMINAL_STATUSES: frozenset[AgentRunStatus] = frozenset(
    {
        AgentRunStatus.SUCCEEDED,
        AgentRunStatus.FAILED,
        AgentRunStatus.TIMED_OUT,
    }
)


@dataclass(frozen=True, slots=True)
class AgentRunId:
    value: str

    def __post_init__(self) -> None:
        if not AGENT_RUN_ID_PATTERN.match(self.value):
            raise DomainValidationError(
                "El identificador de ejecución de agente no tiene un formato válido."
            )

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class WorkspaceChanges:
    """Resumen de lo que el agente tocó. **Recuentos y rutas relativas, nada más.**

    No lleva el diff, ni el contenido de ningún fichero. Saber *qué* se tocó y
    *cuánto* es lo que hace falta para decidir si merece una revisión; el
    contenido se lee en el workspace, que es donde está.

    Las rutas relativas se conservan a propósito —son la parte útil y no revelan
    nada de la máquina—, pero que sean relativas es una invariante, no una
    confianza en quien construye el objeto.
    """

    files_modified: int = 0
    files_created: int = 0
    files_deleted: int = 0
    lines_added: int = 0
    lines_removed: int = 0
    paths: tuple[str, ...] = ()
    paths_truncated: bool = False

    def __post_init__(self) -> None:
        recuentos = (
            ("files_modified", self.files_modified),
            ("files_created", self.files_created),
            ("files_deleted", self.files_deleted),
            ("lines_added", self.lines_added),
            ("lines_removed", self.lines_removed),
        )
        for nombre, valor in recuentos:
            if valor < 0:
                raise DomainValidationError(f"El recuento '{nombre}' no puede ser negativo.")

        if len(self.paths) > MAX_CHANGED_PATHS:
            raise DomainValidationError(
                f"El resumen de cambios no puede listar más de {MAX_CHANGED_PATHS} rutas."
            )

        for ruta in self.paths:
            if not ruta.strip():
                raise DomainValidationError("El resumen de cambios contiene una ruta vacía.")
            if len(ruta) > MAX_PATH_LENGTH:
                raise DomainValidationError(
                    "El resumen de cambios contiene una ruta demasiado larga."
                )
            if ruta.startswith("/"):
                # El mensaje no repite la ruta: contendría justo lo que se rechaza.
                raise DomainValidationError(
                    "El resumen de cambios contiene una ruta absoluta; solo se admiten relativas."
                )
            # Una ruta con '..' se saldría del workspace al interpretarla, y el
            # registro dejaría de significar "dentro del workspace".
            if ".." in ruta.split("/"):
                raise DomainValidationError(
                    "El resumen de cambios contiene una ruta que sale del workspace."
                )
            for prefijo in FORBIDDEN_PATH_PREFIXES:
                if prefijo in ruta:
                    raise DomainValidationError(
                        "El resumen de cambios contiene una ruta absoluta sin redactar."
                    )

    @property
    def total_files(self) -> int:
        return self.files_modified + self.files_created + self.files_deleted

    @property
    def is_empty(self) -> bool:
        """True si el agente no dejó ningún cambio. Es un resultado legítimo."""
        return self.total_files == 0


@dataclass(frozen=True, slots=True)
class AgentRunRecord:
    """Lo que la fábrica guarda de una ejecución de agente.

    **Nunca contiene la descripción de la tarea ni el prompt**: solo
    `prompt_digest` para poder correlacionar, `plan_fingerprint` para saber qué
    plan se ejecutaba y `prompt_chars` como metadato de tamaño. Ver ADR 0010.
    """

    agent_run_id: AgentRunId
    agent_run_request_id: str
    execution_id: str
    workspace_id: WorkspaceId
    project_key: ProjectKey
    model: str
    status: AgentRunStatus
    timeout_seconds: int
    started_at: datetime
    requested_by: str
    prompt_digest: str
    plan_fingerprint: str
    prompt_chars: int
    finished_at: datetime | None = None
    exit_code: int | None = None
    duration_ms: int | None = None
    output: CommandOutput = CommandOutput()
    changes: WorkspaceChanges | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.agent_run_request_id.strip():
            raise DomainValidationError("La ejecución de agente necesita un agent_run_request_id.")
        if not self.execution_id.strip():
            raise DomainValidationError("La ejecución de agente necesita su execution_id.")
        if not self.requested_by.strip():
            raise DomainValidationError("La ejecución de agente debe registrar quién la pidió.")
        if not self.model.strip():
            raise DomainValidationError("La ejecución de agente debe registrar el modelo usado.")
        if not self.prompt_digest.strip():
            raise DomainValidationError(
                "La ejecución de agente debe registrar el digest del prompt."
            )
        if not self.plan_fingerprint.strip():
            raise DomainValidationError("La ejecución de agente debe registrar la huella del plan.")
        if self.prompt_chars <= 0:
            raise DomainValidationError("La longitud del prompt debe ser positiva.")
        if self.timeout_seconds <= 0:
            raise DomainValidationError("El timeout debe ser positivo.")

        en_curso = self.status is AgentRunStatus.RUNNING

        if en_curso and (
            self.finished_at is not None
            or self.exit_code is not None
            or self.duration_ms is not None
            or self.changes is not None
        ):
            raise DomainValidationError(
                "Una ejecución de agente en curso no puede tener fin, código de "
                "salida, duración ni resumen de cambios."
            )

        if not en_curso and (self.finished_at is None or self.duration_ms is None):
            raise DomainValidationError(
                "Una ejecución de agente terminada debe registrar cuándo acabó y cuánto duró."
            )

        if self.duration_ms is not None and self.duration_ms < 0:
            raise DomainValidationError("La duración no puede ser negativa.")

        if self.status is AgentRunStatus.SUCCEEDED and self.exit_code != 0:
            raise DomainValidationError("Una ejecución 'succeeded' debe tener código de salida 0.")

        if self.status is AgentRunStatus.FAILED and self.exit_code == 0:
            raise DomainValidationError("Una ejecución 'failed' no puede tener código de salida 0.")

        # Igual que en el Command Runner: el código que devolvería el sistema
        # tras matar el proceso es el de la señal, y guardarlo haría creer que el
        # agente terminó por su cuenta.
        if self.status is AgentRunStatus.TIMED_OUT and self.exit_code is not None:
            raise DomainValidationError(
                "Una ejecución 'timed_out' no tiene código de salida: se interrumpió."
            )
