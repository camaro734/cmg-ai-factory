"""Reglas puras de agregación del estado de una ejecución en segundo plano.

Sin E/S, sin subprocesos, sin reloj propio: combina lo que ya se sabe por
`ExecutionRecord`, el `AgentRunRecord` más reciente y la `Delivery` más
reciente (si las hay) en una única fase (`RunPhase`) y un mensaje de error
seguro, para que la interfaz no tenga que repetir esta lógica.
"""

from __future__ import annotations

from app.domain.entities.agent_run import AgentRunRecord, AgentRunStatus
from app.domain.entities.delivery import Delivery, DeliveryPhaseName, DeliveryStatus
from app.domain.entities.execution import ExecutionRecord, ExecutionStatus
from app.domain.entities.run_status import RunPhase, RunStatus

#: Mapea la fase de una entrega EN CURSO (avisada por `PublishExecution` antes
#: de intentarla) a la fase visible equivalente.
_PHASE_BY_DELIVERY_PHASE: dict[DeliveryPhaseName, RunPhase] = {
    DeliveryPhaseName.VERIFY: RunPhase.VERIFYING,
    DeliveryPhaseName.COMMIT: RunPhase.COMMITTING,
    DeliveryPhaseName.PUSH: RunPhase.PUBLISHING_BRANCH,
    DeliveryPhaseName.PULL_REQUEST: RunPhase.OPENING_PULL_REQUEST,
}

AGENT_FAILED_MESSAGE = "El agente terminó con un error. Revisa la salida de la ejecución de agente."
AGENT_TIMED_OUT_MESSAGE = "El agente superó el plazo máximo y se interrumpió."


def compute(
    execution: ExecutionRecord,
    latest_agent_run: AgentRunRecord | None,
    latest_delivery: Delivery | None,
    live_delivery_phase: DeliveryPhaseName | None = None,
) -> RunStatus:
    """Calcula la fase visible de una ejecución a partir de sus tres fuentes.

    El orden de las comprobaciones importa: un estado terminal de la ejecución
    (cancelada, fallida al preparar) manda sobre cualquier ejecución de agente
    antigua que pudiera quedar de un intento anterior.
    """
    phase, error = _phase_and_error(
        execution,
        latest_agent_run,
        latest_delivery,
        live_delivery_phase,
    )

    pull_request = latest_delivery.pull_request if latest_delivery is not None else None
    warnings = latest_agent_run.warnings if latest_agent_run is not None else ()
    if latest_delivery is not None:
        warnings = warnings + latest_delivery.warnings

    return RunStatus(
        execution_id=execution.execution_id.value,
        phase=phase,
        agent_run_id=(
            latest_agent_run.agent_run_id.value if latest_agent_run is not None else None
        ),
        agent_run_status=(latest_agent_run.status.value if latest_agent_run is not None else None),
        started_at=latest_agent_run.started_at if latest_agent_run is not None else None,
        finished_at=latest_agent_run.finished_at if latest_agent_run is not None else None,
        duration_ms=latest_agent_run.duration_ms if latest_agent_run is not None else None,
        exit_code=latest_agent_run.exit_code if latest_agent_run is not None else None,
        changes=latest_agent_run.changes if latest_agent_run is not None else None,
        pull_request=pull_request,
        error=error,
        warnings=warnings,
    )


def _phase_and_error(
    execution: ExecutionRecord,
    latest_agent_run: AgentRunRecord | None,
    latest_delivery: Delivery | None,
    live_delivery_phase: DeliveryPhaseName | None,
) -> tuple[RunPhase, str | None]:
    if execution.status in (
        ExecutionStatus.CANCELLED,
        ExecutionStatus.FAILED,
        ExecutionStatus.SECURITY_VETOED,
    ):
        return RunPhase.FAILED, execution.failure_reason

    if execution.status is ExecutionStatus.PENDING_APPROVAL:
        return RunPhase.WAITING_APPROVAL, None

    if execution.status is ExecutionStatus.READY:
        return RunPhase.PENDING, None

    if execution.status is ExecutionStatus.PREPARING_WORKSPACE:
        return RunPhase.PREPARING_WORKSPACE, None

    # El ciclo de vida completo (ADR 0014) tiene su propia vista detallada en
    # `GET .../pipeline`; esta vista agregada lo resume de forma aproximada: un
    # pipeline en curso se ve "ejecutando el agente".
    if execution.status is ExecutionStatus.RUNNING_PIPELINE:
        return RunPhase.RUNNING_AGENT, None

    # Las tres pausas del pipeline a la espera de una persona (investigación,
    # diseño y publicación final) se muestran como tal. Antes AWAITING_APPROVAL
    # se resumía como "completed" y las otras dos ni se contemplaban (caían en
    # las ramas de abajo, que asumen PREPARED): una ejecución que esperaba al
    # administrador parecía terminada, y nadie aprobaba nada.
    if execution.status in (
        ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
        ExecutionStatus.AWAITING_DESIGN_APPROVAL,
        ExecutionStatus.AWAITING_APPROVAL,
    ):
        return RunPhase.AWAITING_APPROVAL, None

    # A partir de aquí, execution.status es PREPARED.
    if latest_agent_run is None:
        return RunPhase.PENDING, None

    if latest_agent_run.status is AgentRunStatus.RUNNING:
        return RunPhase.RUNNING_AGENT, None

    if latest_agent_run.status is AgentRunStatus.FAILED:
        return RunPhase.FAILED, AGENT_FAILED_MESSAGE

    if latest_agent_run.status is AgentRunStatus.TIMED_OUT:
        return RunPhase.FAILED, AGENT_TIMED_OUT_MESSAGE

    # latest_agent_run.status es SUCCEEDED.
    if latest_delivery is None:
        if live_delivery_phase is not None:
            return _PHASE_BY_DELIVERY_PHASE[live_delivery_phase], None
        return RunPhase.COMPLETED, None

    if latest_delivery.status is DeliveryStatus.SUCCEEDED:
        return RunPhase.COMPLETED, None

    fallo = next((fase for fase in latest_delivery.phases if not fase.succeeded), None)
    detalle = fallo.detail if fallo is not None else None
    return RunPhase.FAILED, detalle
