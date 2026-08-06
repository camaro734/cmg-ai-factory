"""Casos de uso del Execution Engine: crear, aprobar, preparar y cancelar.

El motor **coordina, no ejecuta**. En v1 lo único que escribe es su propio
registro y —solo en `prepare`— un workspace, delegando en `CreateWorkspace`. No
ejecuta código, ni tests, ni comandos del catálogo, ni llama a ningún LLM, ni
toca GitHub (ADR 0008).

Regla que gobierna todo el módulo: **el plan que manda es el que recalcula el
servidor**. Lo que envía el cliente solo sirve para reconstruir la petición
(`work_request_id`, `description`, `project_hint`) y para comprobar, mediante la
huella, que está ejecutando el mismo plan que vio. Nada de `risk`, `steps` ni
`requires_human_approval` llega desde fuera.
"""

from __future__ import annotations

import hmac
from dataclasses import replace
from datetime import UTC, datetime

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.application.use_cases.workspace_commands import CreateWorkspace
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.entities.execution import (
    Execution,
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
)
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.exceptions import DomainValidationError
from app.domain.ports.execution_registry import (
    ExecutionAlreadyExistsError,
    ExecutionRegistry,
)
from app.domain.services import execution_rules

logger = get_logger(__name__)

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."

DUPLICATE_MESSAGE = (
    "Ya existe una ejecución para esa petición. Una ejecución cancelada o "
    "fallida no se reutiliza: para reintentar, genera un work_request_id nuevo "
    "y planifica de nuevo."
)

# Frase que un administrador debe escribir literalmente para aprobar un plan de
# riesgo alto. No es un secreto —está en el código y en la interfaz—, es una
# barrera deliberada contra la aprobación por clic accidental.
HIGH_RISK_CONFIRMATION_PHRASE = "Apruebo la ejecución de esta tarea de alto riesgo"

REINFORCED_APPROVAL_REQUIRED_MESSAGE = (
    "Este plan es de riesgo alto y exige aprobación reforzada: marca la "
    "casilla de confirmación y escribe exactamente la frase de aprobación "
    f'"{HIGH_RISK_CONFIRMATION_PHRASE}".'
)

FINGERPLAN_MISMATCH_MESSAGE = (
    "El plan recalculado por el servidor no coincide con la huella enviada. "
    "No se ha creado ninguna ejecución ni ningún workspace. Vuelve a planificar "
    "y reintenta con el plan resultante."
)

WORKSPACE_FAILURE_MESSAGE = (
    "No se ha podido preparar el workspace. La ejecución queda en estado "
    "'failed'; consúltala para ver el motivo."
)


def _now() -> datetime:
    return datetime.now(UTC)


class _ExecutionCommand:
    def __init__(self, registry: ExecutionRegistry) -> None:
        self._registry = registry

    def _load(self, execution_id: str) -> ExecutionRecord:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso
            # para quien llama: no existe.
            raise NotFoundError(EXECUTION_NOT_FOUND) from exc

        record = self._registry.get(identificador)
        if record is None:
            raise NotFoundError(EXECUTION_NOT_FOUND)
        return record

    @staticmethod
    def _require_transition(record: ExecutionRecord, destino: ExecutionStatus) -> None:
        if not execution_rules.can_transition(record.status, destino):
            raise ConflictError(
                f"No se puede pasar de '{record.status.value}' a '{destino.value}'."
            )


class CreateExecution(_ExecutionCommand):
    """Registra la intención de ejecutar un plan. **No escribe en ningún repositorio.**"""

    def __init__(self, registry: ExecutionRegistry, planner: PlanWorkRequest) -> None:
        super().__init__(registry)
        self._planner = planner

    def execute(
        self,
        work_request_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        created_by: str,
        *,
        unblocked: bool = False,
        visual: bool | None = None,
        research: bool | None = None,
        auto_publish: bool = False,
    ) -> Execution:
        # WorkRequest valida id y descripción; lanza DomainValidationError (422).
        # `visual` (ADR 0019) y `research` (ADR 0020) son preferencias del
        # usuario: el servidor recalcula el valor autoritativo con la heurística
        # del planner y lo persiste; no se confía en el cliente para ello.
        request = WorkRequest(
            id=work_request_id,
            description=description,
            project_hint=project_hint,
            visual_override=visual,
            research_override=research,
        )

        execution_id = execution_rules.build_execution_id(request.id)

        # Comprobación temprana para dar un 409 claro. La garantía real la da
        # `save_new`, que es atómica: esto solo evita trabajo inútil.
        if self._registry.get(execution_id) is not None:
            raise ConflictError(DUPLICATE_MESSAGE)

        # El plan lo produce el servidor, siempre. Determinista y sin LLM (ADR
        # 0004). `unblocked` solo lo pone el desbloqueo por administrador (ADR
        # 0016), gobernado por permiso arriba; un bloqueo de mutación de secretos
        # sigue bloqueado aunque venga con la marca.
        plan = self._planner.execute(request, unblocked=unblocked)
        calculada = execution_rules.plan_fingerprint(plan)

        if not _fingerprints_match(calculada, plan_fingerprint):
            logger.info(
                "huella_de_plan_no_coincide",
                execution_id=execution_id.value,
                work_request_id=request.id,
                created_by=created_by,
            )
            # Ni registro, ni workspace, ni pista de cuál era la huella correcta.
            raise ConflictError(FINGERPLAN_MISMATCH_MESSAGE)

        if plan.risk is RiskLevel.BLOCKED:
            logger.info(
                "ejecucion_rechazada_plan_bloqueado",
                execution_id=execution_id.value,
                work_request_id=request.id,
                created_by=created_by,
            )
            # La condición de desbloqueo la escribimos nosotros en las reglas de
            # planificación: es segura de mostrar.
            raise ConflictError(
                "El plan está bloqueado y no puede ejecutarse. "
                f"Condición para desbloquearlo: {plan.unblock_condition}"
            )

        ahora = _now()
        record = ExecutionRecord(
            execution_id=execution_id,
            work_request_id=request.id,
            project_key=plan.project,
            agent=plan.agent,
            risk=plan.risk,
            requires_human_approval=plan.requires_human_approval,
            # Solo orden y código: el texto de los pasos se queda fuera.
            steps=execution_rules.safe_steps(plan),
            step_count=len(plan.steps),
            plan_fingerprint=calculada,
            description_digest=execution_rules.description_digest(request.description),
            branch=execution_rules.build_branch(request.id),
            status=(
                ExecutionStatus.PENDING_APPROVAL
                if plan.requires_human_approval
                else ExecutionStatus.READY
            ),
            created_at=ahora,
            created_by=created_by,
            updated_at=ahora,
            unblocked=unblocked,
            visual=plan.visual,
            research=plan.research,
            auto_publish=auto_publish,
        )

        try:
            self._registry.save_new(record)
        except ExecutionAlreadyExistsError as exc:
            # Dos peticiones simultáneas: gana una, y la otra ve un 409.
            raise ConflictError(DUPLICATE_MESSAGE) from exc

        logger.info(
            "ejecucion_creada",
            execution_id=execution_id.value,
            project=plan.project.value,
            risk=plan.risk.value,
            status=record.status.value,
            created_by=created_by,
        )
        return _with_warnings(record)


#: Riesgos que exigen aprobación reforzada: casilla de confirmación marcada y
#: la frase de aprobación escrita literalmente. Un riesgo medio solo exige la
#: confirmación simple de llamar al endpoint (ya protegido por permiso de
#: administración); un riesgo bajo ni siquiera pasa por aquí. Un plan
#: bloqueado nunca llega a ser una ejecución, así que nunca llega hasta aquí.
REINFORCED_APPROVAL_RISKS: frozenset[RiskLevel] = frozenset({RiskLevel.HIGH})


class ApproveExecution(_ExecutionCommand):
    """Aprobación humana previa. Solo desde `pending_approval`.

    Riesgo alto exige aprobación **reforzada**: `confirmed` debe ser `True` y
    `confirmation_phrase` debe coincidir, literalmente, con
    `HIGH_RISK_CONFIRMATION_PHRASE`. Riesgo medio solo exige la confirmación
    simple de invocar el endpoint, que ya está restringido a administración
    (`Permission.APPROVE_EXECUTION`).
    """

    def execute(
        self,
        execution_id: str,
        approved_by: str,
        confirmed: bool = False,
        confirmation_phrase: str = "",
    ) -> Execution:
        record = self._load(execution_id)
        self._require_transition(record, ExecutionStatus.READY)

        if record.risk in REINFORCED_APPROVAL_RISKS:
            frase_correcta = confirmation_phrase.strip() == HIGH_RISK_CONFIRMATION_PHRASE
            if not confirmed or not frase_correcta:
                logger.info(
                    "aprobacion_reforzada_rechazada",
                    execution_id=record.execution_id.value,
                    risk=record.risk.value,
                    approved_by=approved_by,
                    confirmed=confirmed,
                    phrase_matches=frase_correcta,
                )
                raise ConflictError(REINFORCED_APPROVAL_REQUIRED_MESSAGE)

        ahora = _now()
        aprobado = replace(
            record,
            status=ExecutionStatus.READY,
            approved_at=ahora,
            # Sale de la credencial autenticada, nunca del cuerpo de la petición.
            approved_by=approved_by,
            updated_at=ahora,
        )
        self._registry.update(aprobado)

        # Auditoría: quién aprobó, cuándo, con qué nivel de riesgo, sobre qué
        # proyecto y qué ejecución resultó. Nunca la descripción de la
        # petición ni ningún secreto.
        logger.info(
            "ejecucion_aprobada",
            execution_id=aprobado.execution_id.value,
            work_request_id=aprobado.work_request_id,
            project=aprobado.project_key.value,
            risk=aprobado.risk.value,
            reinforced_approval=aprobado.risk in REINFORCED_APPROVAL_RISKS,
            approved_by=approved_by,
            approved_at=ahora.isoformat(),
            resulting_status=aprobado.status.value,
        )
        return _with_warnings(aprobado)


class PrepareExecution(_ExecutionCommand):
    """Crea el workspace de la ejecución. Único punto del motor que escribe fuera.

    El workspace lo crea `CreateWorkspace` con sus nueve validaciones y su lista
    blanca de git (ADR 0007); aquí no se reimplementa nada de eso.
    """

    def __init__(self, registry: ExecutionRegistry, create_workspace: CreateWorkspace) -> None:
        super().__init__(registry)
        self._create_workspace = create_workspace

    def execute(self, execution_id: str, prepared_by: str) -> Execution:
        record = self._load(execution_id)
        self._require_transition(record, ExecutionStatus.PREPARING_WORKSPACE)

        # El estado se persiste ANTES de tocar nada: si el proceso cae durante
        # la creación, queda el rastro en 'preparing_workspace' y se detecta al
        # consultar. No se recupera solo (ADR 0008).
        preparando = replace(
            record,
            status=ExecutionStatus.PREPARING_WORKSPACE,
            updated_at=_now(),
        )
        self._registry.update(preparando)

        try:
            workspace = self._create_workspace.execute(
                project_key=preparando.project_key.value,
                branch=preparando.branch.value,
                created_by=prepared_by,
            )
        except Exception as exc:
            # El detalle —que puede llevar rutas o stderr de git— se queda en el
            # log del servidor. Hacia fuera va un motivo escrito por nosotros.
            logger.error(
                "preparacion_de_workspace_fallida",
                execution_id=preparando.execution_id.value,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            fallida = replace(
                preparando,
                status=ExecutionStatus.FAILED,
                failure_reason=_safe_failure_reason(exc),
                updated_at=_now(),
            )
            self._registry.update(fallida)
            raise ConflictError(WORKSPACE_FAILURE_MESSAGE) from exc

        preparada = replace(
            preparando,
            status=ExecutionStatus.PREPARED,
            workspace_id=workspace.record.workspace_id,
            updated_at=_now(),
        )
        self._registry.update(preparada)

        logger.info(
            "ejecucion_preparada",
            execution_id=preparada.execution_id.value,
            workspace_id=workspace.record.workspace_id.value,
            branch=preparada.branch.value,
            prepared_by=prepared_by,
        )
        return _with_warnings(preparada)


class CancelExecution(_ExecutionCommand):
    """Cancela antes de que se modifique una sola línea de código.

    **Nunca** elimina el workspace ni la rama: si la ejecución estaba preparada,
    se devuelve el `workspace_id` para que un admin decida después qué hacer con
    él (ADR 0007 y 0008).
    """

    def execute(self, execution_id: str, cancelled_by: str) -> Execution:
        record = self._load(execution_id)
        self._require_transition(record, ExecutionStatus.CANCELLED)

        ahora = _now()
        cancelada = replace(
            record,
            status=ExecutionStatus.CANCELLED,
            cancelled_at=ahora,
            cancelled_by=cancelled_by,
            updated_at=ahora,
        )
        self._registry.update(cancelada)

        logger.info(
            "ejecucion_cancelada",
            execution_id=cancelada.execution_id.value,
            previous_status=record.status.value,
            workspace_id=(
                cancelada.workspace_id.value if cancelada.workspace_id is not None else None
            ),
            workspace_preserved=cancelada.workspace_id is not None,
            cancelled_by=cancelled_by,
        )
        return _with_warnings(cancelada)


def _with_warnings(record: ExecutionRecord) -> Execution:
    """Los avisos los calcula el dominio, iguales aquí y al consultar."""
    return Execution(record=record, warnings=execution_rules.warnings_for(record, _now()))


def _fingerprints_match(calculada: str, recibida: str) -> bool:
    """Comparación en tiempo constante.

    La huella no es un secreto, pero compararla con `==` filtraría por tiempo
    cuántos caracteres iniciales acierta quien la envía, y eso convierte
    adivinarla en un problema lineal en lugar de exponencial.
    """
    return hmac.compare_digest(calculada, recibida.strip().lower())


def _safe_failure_reason(exc: Exception) -> str:
    """Motivo apto para mostrar.

    Solo se propaga el texto de los errores que escribimos nosotros
    (`ConflictError`, `DomainValidationError`), cuyos mensajes están redactados
    a mano y no contienen rutas ni stderr. Cualquier otra cosa se sustituye por
    un mensaje genérico: el detalle queda en el log.
    """
    if isinstance(exc, ConflictError | DomainValidationError):
        return str(exc)
    return "Error interno al preparar el workspace."
