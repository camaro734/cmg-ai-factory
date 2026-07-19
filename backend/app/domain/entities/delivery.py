"""Entidades de la Entrega (Delivery): la fase posterior al agente.

Una *entrega* es lo que la fábrica hace **después** de que un agente termine
correctamente y deje cambios: ejecutar las verificaciones automáticas
declaradas para el proyecto, y solo si todas pasan, generar un mensaje de
commit, `git add` + commit, subir la rama `ai/*` al remoto y abrir un Pull
Request contra la rama principal.

Lo que esta fase **no** hace, y no puede hacer:

- fusionar el Pull Request: la aprobación final siempre es de una persona
  (AGENTS.md). El puerto de la forja ni siquiera expone una operación de merge.
- hacer `push` a la rama principal: solo se sube la rama `ai/*` de la ejecución.
- ejecutarse si el agente no terminó `succeeded` o no dejó cambios.
- ejecutarse sin aprobación humana previa cuando el riesgo es medium, high o
  blocked.
- hacer commit, push o abrir un Pull Request si alguna verificación falla: la
  entrega se bloquea entera, con las tres fases siguientes en `SKIPPED`.
- ejecutar un comando distinto de los que el catálogo del proyecto ya declara
  (ADR 0009): la verificación no acepta comandos libres, ni argumentos, ni red
  propia; reutiliza exactamente las mismas comprobaciones del Command Runner.

Lo que este registro **no** contiene, a propósito:

- la descripción de la tarea ni el prompt: el mensaje de commit y el cuerpo del
  Pull Request se construyen de forma determinista, sin una sola palabra escrita
  por el usuario (ver `domain/services/delivery_rules.py`),
- rutas absolutas: ni la del workspace, ni la del repositorio,
- el diff ni el `stderr` de git: el desenlace de cada fase lleva un detalle que
  escribimos nosotros, nunca la salida cruda de `commit`/`push`/Pull Request.

La excepción es `command_results`: la salida de cada preparación de
dependencias ('uv sync', 'npm ci') y cada verificación (lint, typecheck, test,
build) que la fase VERIFY llegó a lanzar. Ya pasó por
`domain/services/output_safety.safe_output` —acotada, sin rutas absolutas, sin
secretos, igual que la de una ejecución de comando (ver
`domain/entities/command_run.py`)— así que exponerla no repite el error que el
resto de este registro evita a propósito.

Las cuatro fases son un conjunto cerrado y van siempre en el mismo orden:
verificar, luego commit, luego push, luego Pull Request. Que el resultado sea
coherente —una fase fallida no puede ir seguida de otra con éxito, y el Pull
Request solo existe si su fase terminó bien— es una **invariante**, no una
comprobación que otra capa pueda saltarse.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.entities.command_run import CommandOutput, CommandRunStatus
from app.domain.entities.project_command import CommandName
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.ports.git_provider import PullRequest


class DeliveryPhaseName(StrEnum):
    """Las cuatro fases de una entrega, en el orden en que se ejecutan.

    Los valores son contrato: se leen desde respuestas HTTP y se muestran en el
    panel. Se añaden códigos nuevos, pero no se renombran los existentes.
    """

    VERIFY = "verify"
    COMMIT = "commit"
    PUSH = "push"
    PULL_REQUEST = "pull_request"


#: Orden canónico de las fases. Una entrega registra exactamente estas cuatro,
#: en esta secuencia: verificar, luego commit, luego push, luego Pull Request.
DELIVERY_PHASE_ORDER: tuple[DeliveryPhaseName, ...] = (
    DeliveryPhaseName.VERIFY,
    DeliveryPhaseName.COMMIT,
    DeliveryPhaseName.PUSH,
    DeliveryPhaseName.PULL_REQUEST,
)


class DeliveryPhaseStatus(StrEnum):
    """Desenlace de una fase.

    `SKIPPED` es para las fases que no llegaron a intentarse porque una anterior
    falló: distinguirlo de `FAILED` deja claro en el panel qué se probó y qué no.
    """

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class DeliveryStatus(StrEnum):
    """Desenlace global de la entrega. Sin estados intermedios.

    La entrega es síncrona (ver ADR 0011): cuando la petición responde, ya ha
    terminado. Un estado `running` mentiría sobre lo que el sistema devuelve.
    """

    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DeliveryPhaseResult:
    """El desenlace de una fase, con un detalle escrito por nosotros.

    `detail` es opcional y, cuando existe, es un mensaje nuestro: nunca el
    `stderr` de git, ni una ruta absoluta, ni el diff. Quien construye este
    objeto es responsable de que así sea, igual que en el resto de registros.
    """

    name: DeliveryPhaseName
    status: DeliveryPhaseStatus
    detail: str | None = None

    def __post_init__(self) -> None:
        if self.detail is not None and not self.detail.strip():
            raise DomainValidationError("El detalle de una fase, si existe, no puede ir en blanco.")

    @property
    def succeeded(self) -> bool:
        return self.status is DeliveryPhaseStatus.SUCCEEDED


class DeliveryCommandKind(StrEnum):
    """Si un resultado de comando viene de preparar dependencias o de verificar."""

    PREPARE = "prepare"
    VERIFY = "verify"


@dataclass(frozen=True, slots=True)
class DeliveryCommandResult:
    """El desenlace de una preparación o verificación concreta, con su salida.

    `output` ya pasó por `output_safety.safe_output`: acotada, sin rutas
    absolutas y sin secretos (`CommandOutput` lo impone como invariante). Quien
    construye este objeto es responsable de no saltarse ese camino, igual que en
    el resto de registros de la fábrica.
    """

    kind: DeliveryCommandKind
    command_name: CommandName
    status: CommandRunStatus
    exit_code: int | None
    output: CommandOutput = CommandOutput()

    def __post_init__(self) -> None:
        # Mismo criterio que `CommandRunRecord`: un timeout no tiene código de
        # salida propio, y "succeeded" significa exactamente exit_code == 0.
        if self.status is CommandRunStatus.SUCCEEDED and self.exit_code != 0:
            raise DomainValidationError("Un resultado 'succeeded' debe tener código de salida 0.")
        if self.status is CommandRunStatus.FAILED and self.exit_code == 0:
            raise DomainValidationError("Un resultado 'failed' no puede tener código de salida 0.")
        if self.status is CommandRunStatus.TIMED_OUT and self.exit_code is not None:
            raise DomainValidationError("Un resultado 'timed_out' no tiene código de salida.")


@dataclass(frozen=True, slots=True)
class Delivery:
    """Lo que la fábrica devuelve de una entrega. Nunca contiene secretos.

    Invariantes, comprobadas aquí para que no puedan sortearse desde otra capa:

    - Las fases son exactamente las cuatro conocidas y en su orden canónico.
    - Una fase fallida no puede ir seguida de una con éxito: en cuanto una falla,
      las siguientes son `SKIPPED`.
    - `status` es `SUCCEEDED` si y solo si las cuatro fases lo son.
    - El Pull Request existe si y solo si su fase terminó con éxito.
    - La rama que se entrega es `ai/*` y nunca la rama base: no se sube nada a la
      rama principal.
    """

    execution_id: str
    project_key: ProjectKey
    branch: str
    base_branch: str
    status: DeliveryStatus
    phases: tuple[DeliveryPhaseResult, ...]
    commit_message: str
    started_at: datetime
    finished_at: datetime
    pull_request: PullRequest | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    command_results: tuple[DeliveryCommandResult, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.execution_id.strip():
            raise DomainValidationError("La entrega necesita su execution_id.")
        if not self.commit_message.strip():
            raise DomainValidationError("La entrega debe registrar el mensaje de commit generado.")

        # La rama que se entrega nunca puede ser la base: subir a la rama
        # principal está prohibido, y la invariante se codifica aquí para que
        # tampoco pueda construirse un registro que diga lo contrario.
        if not self.branch.startswith("ai/"):
            raise DomainValidationError("Solo se entrega una rama 'ai/'; nunca la rama principal.")
        if self.branch == self.base_branch:
            raise DomainValidationError("La rama entregada no puede coincidir con la rama base.")

        nombres = tuple(phase.name for phase in self.phases)
        if nombres != DELIVERY_PHASE_ORDER:
            raise DomainValidationError(
                "Una entrega debe registrar las cuatro fases (verify, commit, "
                "push, pull_request) en su orden canónico."
            )

        # Una fase fallida o saltada no puede ir seguida de una con éxito: sería
        # imposible (no se sube sin commit, no se abre un PR sin push) y haría
        # que el registro mintiera sobre lo que llegó a ocurrir.
        vista_no_exito = False
        for phase in self.phases:
            if vista_no_exito and phase.status is DeliveryPhaseStatus.SUCCEEDED:
                raise DomainValidationError(
                    "Una fase con éxito no puede ir detrás de una que falló o se saltó."
                )
            if phase.status is not DeliveryPhaseStatus.SUCCEEDED:
                vista_no_exito = True

        todas_ok = all(phase.succeeded for phase in self.phases)
        if todas_ok != (self.status is DeliveryStatus.SUCCEEDED):
            raise DomainValidationError(
                "El estado global de la entrega debe coincidir con el de sus fases."
            )

        pr_phase = self.phases[DELIVERY_PHASE_ORDER.index(DeliveryPhaseName.PULL_REQUEST)]
        if (self.pull_request is not None) != pr_phase.succeeded:
            raise DomainValidationError(
                "El Pull Request existe si y solo si su fase terminó con éxito."
            )

        # El PR, si existe, apunta a la rama entregada: no a otra cualquiera.
        if self.pull_request is not None and self.pull_request.branch != self.branch:
            raise DomainValidationError(
                "El Pull Request registrado no corresponde a la rama entregada."
            )

        combinaciones = [(r.kind, r.command_name) for r in self.command_results]
        if len(set(combinaciones)) != len(combinaciones):
            raise DomainValidationError(
                "La entrega repite el resultado de una misma preparación o verificación."
            )
