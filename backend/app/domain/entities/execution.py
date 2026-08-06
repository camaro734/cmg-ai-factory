"""Entidades del Execution Engine.

Una *ejecución* es el seguimiento de un `ExecutionPlan` ya aprobado. En v1 llega
como mucho hasta `prepared`: se registra la intención y se prepara un workspace,
pero **nada ejecuta código, ni llama a un LLM, ni toca GitHub** (ADR 0008).

`ExecutionRecord` es lo que se persiste; `Execution` es lo que se devuelve, y
añade los avisos calculados en el momento de la consulta.

Lo que este registro **no** contiene, a propósito:

- la descripción de la petición (solo su digest, para poder correlacionar),
- el texto de los pasos del plan, que incrusta esa descripción,
- rutas absolutas: la ruta del workspace vive en el registro de workspaces.

Lo que **sí** contiene, para que una ejecución no sea opaca: sus fases, como
`(orden, código estable)`. El código sale de un conjunto cerrado
(`PlanStepKind`), así que por construcción no puede colar texto libre.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError

# exec--<slug legible>--<hash corto del work_request_id>
#
# Sin puntos ni barras: el identificador llega por URL y da nombre a un fichero
# del registro, así que no debe poder expresar una travesía de rutas.
EXECUTION_ID_PATTERN = re.compile(r"^exec--[a-z0-9][a-z0-9\-]*--[0-9a-f]{12}$")


class ExecutionStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    READY = "ready"
    PREPARING_WORKSPACE = "preparing_workspace"
    PREPARED = "prepared"
    # Estados del ciclo de vida completo (ADR 0014). El pipeline arranca sobre una
    # ejecución `prepared` y la lleva por estas fases; `prepared` deja de ser
    # terminal como consecuencia, pero solo hacia `running_pipeline` (y sigue
    # pudiendo cancelarse, ver `execution_rules.ALLOWED_TRANSITIONS`).
    RUNNING_PIPELINE = "running_pipeline"
    # Pausa aprobable de la fase de investigación (ADR 0020): en una tarea con
    # "Investigar antes", el pipeline genera el informe de investigación y se
    # detiene aquí, soltando el bloqueo global, a la espera de que una persona lo
    # apruebe, pida más o lo salte. NO es terminal: la máquina vuelve a entrar por
    # decisión humana, y sobrevive a un reinicio porque no hay trabajo vivo.
    AWAITING_RESEARCH_APPROVAL = "awaiting_research_approval"
    # Pausa aprobable de la fase de diseño (ADR 0019): en una tarea visual el
    # pipeline genera el mockup y se detiene aquí, soltando el bloqueo global, a
    # la espera de que una persona lo apruebe, pida cambios o lo salte. NO es
    # terminal: la máquina vuelve a entrar por decisión humana. Sobrevive a un
    # reinicio porque no hay trabajo vivo mientras espera.
    AWAITING_DESIGN_APPROVAL = "awaiting_design_approval"
    # Un veto de seguridad detiene el pipeline: es terminal para la máquina y los
    # hallazgos quedan persistidos en el registro del pipeline (ADR 0014).
    SECURITY_VETOED = "security_vetoed"
    # Fin del pipeline: el Pull Request está abierto y espera la ÚNICA
    # intervención humana entre aprobar el plan y producción (ADR 0017): un
    # administrador lee el informe del revisor y aprueba o rechaza de un clic.
    AWAITING_APPROVAL = "awaiting_approval"
    # Aprobación de un clic (ADR 0017): la fábrica fusionó el Pull Request. Para
    # un proyecto que no se autodespliega, es terminal; para la propia fábrica,
    # encadena el autodespliegue (`deploying`).
    MERGED = "merged"
    # Rechazo con motivo: el Pull Request se cerró con el motivo como comentario.
    REJECTED = "rejected"
    # Autodespliegue de la fábrica (ADR 0017), en curso fuera de este proceso.
    DEPLOYING = "deploying"
    # El autodespliegue terminó sano (healthcheck verde).
    DEPLOYED = "deployed"
    # El autodespliegue falló y se revirtió al commit anterior; el servicio sigue
    # en pie. El log completo queda visible en la UI.
    DEPLOY_FAILED = "deploy_failed"
    CANCELLED = "cancelled"
    FAILED = "failed"


#: Estados de los que ya no se sale **por la máquina**. `prepared` ya no está
#: aquí: el pipeline puede arrancar desde él (ADR 0014). `awaiting_approval` sí:
#: sacar de ahí una ejecución es fusionar el Pull Request, y eso solo lo hace una
#: persona, fuera de la máquina de estados.
TERMINAL_STATUSES: frozenset[ExecutionStatus] = frozenset(
    {
        ExecutionStatus.SECURITY_VETOED,
        # `awaiting_approval` deja de ser terminal (ADR 0017): un administrador
        # aprueba o rechaza, y esa es la única puerta que la saca de aquí.
        ExecutionStatus.MERGED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.DEPLOYED,
        ExecutionStatus.DEPLOY_FAILED,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.FAILED,
    }
)

#: Estados en los que la ejecución ya tiene un workspace preparado por
#: construcción: todos vienen de `prepared` o son él. La invariante de
#: `ExecutionRecord` exige `workspace_id` en ellos.
_WORKSPACE_BACKED_STATUSES: frozenset[ExecutionStatus] = frozenset(
    {
        ExecutionStatus.PREPARED,
        ExecutionStatus.RUNNING_PIPELINE,
        ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
        ExecutionStatus.AWAITING_DESIGN_APPROVAL,
        ExecutionStatus.SECURITY_VETOED,
        ExecutionStatus.AWAITING_APPROVAL,
    }
)


@dataclass(frozen=True, slots=True)
class ExecutionId:
    value: str

    def __post_init__(self) -> None:
        if not EXECUTION_ID_PATTERN.match(self.value):
            raise DomainValidationError("El identificador de ejecución no tiene un formato válido.")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class ExecutionStep:
    """Una fase de la ejecución, sin una sola palabra escrita por el usuario.

    Es la representación segura de un `PlanStep`: se queda con el orden y el
    código, y descarta el texto.
    """

    order: int
    kind: PlanStepKind

    def __post_init__(self) -> None:
        if self.order < 1:
            raise DomainValidationError("El orden de una fase empieza en 1.")


@dataclass(frozen=True, slots=True)
class ExecutionRecord:
    """Lo que la fábrica guarda de una ejecución. Nunca contiene secretos.

    `plan_fingerprint` es la huella del plan **recalculado por el servidor**, no
    la que envió el cliente: si ambas no coincidían, la ejecución no llegó a
    crearse.
    """

    execution_id: ExecutionId
    work_request_id: str
    project_key: ProjectKey
    agent: AgentRole
    risk: RiskLevel
    requires_human_approval: bool
    steps: tuple[ExecutionStep, ...]
    step_count: int
    plan_fingerprint: str
    description_digest: str
    branch: AiBranch
    status: ExecutionStatus
    created_at: datetime
    created_by: str
    updated_at: datetime
    approved_at: datetime | None = None
    approved_by: str | None = None
    cancelled_at: datetime | None = None
    cancelled_by: str | None = None
    workspace_id: WorkspaceId | None = None
    failure_reason: str | None = None
    # Desbloqueo por administrador (ADR 0016): la ejecución nace de un plan que un
    # administrador desbloqueó, con justificación y auditoría. El pipeline lo lee
    # para reconstruir el plan sin volver a bloquearlo. Solo el caso de uso de
    # desbloqueo lo pone a True; jamás llega desde el cliente.
    unblocked: bool = False
    # La tarea es visual (interfaz/apariencia): el pipeline inserta la fase de
    # diseño antes del developer (ADR 0019). Lo fija el servidor al re-planificar
    # (heurística de `planning_rules` u override del usuario), nunca es un dato de
    # confianza que llegue del cliente. Por defecto False: un registro anterior se
    # lee sin cambios.
    visual: bool = False
    # La tarea lleva investigación previa (ADR 0020): el pipeline inserta la fase
    # de investigación al principio, antes del diseño y del developer. Mismo
    # contrato que `visual`: lo fija el servidor al re-planificar, y por defecto
    # False para que un registro anterior se lea sin cambios.
    research: bool = False
    # Publicación automática (ADR 0022): quien creó la tarea decidió POR
    # ADELANTADO que, si el pipeline termina en verde, se apruebe sola cada
    # pausa y se publique (fusionar el PR y, en la fábrica, desplegar). Es una
    # preferencia explícita del creador — la aprobación humana movida al
    # principio —, nunca un valor calculado. Por defecto False: sin marcarla,
    # el flujo con pausas de siempre.
    auto_publish: bool = False

    def __post_init__(self) -> None:
        if not self.work_request_id.strip():
            raise DomainValidationError("La ejecución necesita el identificador de la petición.")
        if not self.created_by.strip():
            raise DomainValidationError("La ejecución debe registrar quién la creó.")
        if not self.plan_fingerprint:
            raise DomainValidationError("La ejecución debe registrar la huella de su plan.")
        if self.step_count < 0:
            raise DomainValidationError("El número de pasos no puede ser negativo.")

        # Si ambos pudieran discrepar, el recuento diría una cosa y las fases
        # otra, y no habría forma de saber cuál miente.
        if self.step_count != len(self.steps):
            raise DomainValidationError("El número de pasos no coincide con las fases registradas.")

        if [step.order for step in self.steps] != list(range(1, len(self.steps) + 1)):
            raise DomainValidationError("Las fases deben ir numeradas de 1 a N, sin huecos.")

        # Un plan bloqueado no llega nunca a ser una ejecución: se rechaza antes
        # de crear registro. La invariante se codifica aquí para que tampoco
        # pueda construirse por otra vía.
        if self.risk is RiskLevel.BLOCKED:
            raise DomainValidationError("Un plan bloqueado no puede convertirse en ejecución.")

        # Espejo de la invariante de ExecutionPlan: sin aprobación previa, un
        # riesgo distinto de 'low' no puede estar listo para ejecutarse.
        if self.risk is not RiskLevel.LOW and not self.requires_human_approval:
            raise DomainValidationError(
                f"Una ejecución de riesgo '{self.risk}' exige aprobación humana previa."
            )

        # Solo se puede estar aprobado si se sabe quién y cuándo.
        if (self.approved_at is None) != (self.approved_by is None):
            raise DomainValidationError(
                "La aprobación necesita autor y fecha, o ninguno de los dos."
            )

        if self.status in _WORKSPACE_BACKED_STATUSES and self.workspace_id is None:
            raise DomainValidationError("Una ejecución preparada debe registrar su workspace.")


@dataclass(frozen=True, slots=True)
class Execution:
    """Una ejecución con los avisos calculados en el momento de consultarla."""

    record: ExecutionRecord
    warnings: tuple[str, ...] = field(default_factory=tuple)
