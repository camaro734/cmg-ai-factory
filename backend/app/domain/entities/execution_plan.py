"""Entidad ExecutionPlan: lo que el Orchestrator propone hacer con una petición.

Un plan es una propuesta, nunca una ejecución. Las invariantes de seguridad se
comprueban aquí, en la entidad, para que no puedan sortearse desde otra capa.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.entities.agent import AgentRole
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    # Un plan bloqueado nunca llega a convertirse en ejecución: no propone
    # pasos y no admite ninguna política que lo desbloquee (ver
    # `planning_rules`). Es el techo de riesgo del Orchestrator v1.
    BLOCKED = "blocked"


class PlanStepKind(StrEnum):
    """Código estable de la fase que representa un paso.

    Existe para poder decir **qué** se hará sin arrastrar el texto del paso, que
    incrusta la descripción escrita por quien pide la tarea. Es un conjunto
    cerrado: por construcción no puede contener texto libre, ni rutas, ni
    nombres internos (ADR 0008).

    Los valores son contrato: se leen desde registros ya guardados, así que se
    añaden códigos nuevos pero **no se renombran los existentes**.
    """

    PREPARE_WORKSPACE = "prepare_workspace"
    SECURITY_PRECHECK = "security_precheck"
    IMPLEMENT_CHANGE = "implement_change"
    RUN_VERIFICATIONS = "run_verifications"
    GENERATE_REPORT = "generate_report"
    OPEN_PULL_REQUEST = "open_pull_request"
    HUMAN_REVIEW = "human_review"


@dataclass(frozen=True, slots=True)
class PlanStep:
    """Un paso propuesto.

    `description` es legible pero **no es seguro de persistir**: incrusta la
    petición del usuario. `kind` es la versión que sí se puede guardar y mostrar.
    """

    order: int
    description: str
    kind: PlanStepKind


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Plan propuesto para una WorkRequest.

    `requires_human_approval` significa: *requiere aprobación humana antes de que
    cualquier agente empiece a ejecutar la tarea*. La aprobación final del Pull
    Request es una regla global distinta (ver AGENTS.md) y es obligatoria
    siempre, también cuando este campo es False.
    """

    work_request_id: str
    project: ProjectKey
    agent: AgentRole
    provider: str
    model: str
    risk: RiskLevel
    steps: tuple[PlanStep, ...]
    requires_human_approval: bool
    rationale: tuple[str, ...]
    unblock_condition: str | None = None
    # Áreas previsiblemente afectadas ("credenciales y secretos", "infraestructura
    # y sistemas en producción"...) y medidas de seguridad exigidas antes de
    # aprobar. Ambas son texto de un vocabulario cerrado, nunca la petición del
    # usuario: seguras de mostrar y de auditar (ver `planning_rules`).
    affected_areas: tuple[str, ...] = ()
    required_security_measures: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.rationale:
            raise DomainValidationError("Un plan debe explicar por qué se ha decidido así.")

        if self.risk is not RiskLevel.LOW and not self.requires_human_approval:
            raise DomainValidationError(
                f"Un plan de riesgo '{self.risk}' exige aprobación humana previa."
            )

        if self.risk is RiskLevel.BLOCKED:
            if self.steps:
                raise DomainValidationError(
                    "Un plan bloqueado no puede contener pasos ejecutables."
                )
            if not self.unblock_condition:
                raise DomainValidationError(
                    "Un plan bloqueado debe indicar qué condición permitiría continuar."
                )
        elif not self.steps:
            raise DomainValidationError("Un plan no bloqueado debe proponer pasos.")

        # Un plan ejecutable de riesgo alto debe decir, sin ambigüedad, qué
        # medidas de seguridad exige antes de aprobarlo: es justo lo que se
        # muestra en la ventana de confirmación reforzada.
        if self.risk is RiskLevel.HIGH and not self.required_security_measures:
            raise DomainValidationError(
                "Un plan de riesgo 'high' debe declarar las medidas de seguridad requeridas."
            )
