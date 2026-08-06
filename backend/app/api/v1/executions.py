"""Execution Engine: coordinación de un plan ya aprobado.

Lo que estos endpoints **no** hacen, y no pueden hacer en v1: ejecutar Claude
Code, llamar a un LLM, ejecutar comandos del catálogo o pruebas, modificar
ficheros, hacer commit o push, abrir Pull Requests, hablar con GitHub o tocar
producción (ADR 0008). El motor llega hasta preparar un workspace vacío.

Cada acción sensible tiene su propio permiso: registrar una ejecución, aprobarla,
prepararla y cancelarla son cuatro decisiones distintas.

Ninguna respuesta incluye rutas, stderr de git ni la descripción de la petición.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    get_approve_delivery,
    get_approve_execution,
    get_cancel_execution,
    get_create_execution,
    get_execution,
    get_execution_run_status,
    get_list_executions,
    get_prepare_execution,
    get_reject_delivery,
)
from app.api.security import require_permission
from app.api.v1.schemas import (
    ApproveExecutionRequest,
    CreateExecutionRequest,
    DeliveryDecisionResponse,
    ExecutionListResponse,
    ExecutionResponse,
    RejectDeliveryRequest,
    RunStatusResponse,
)
from app.application.use_cases.deploy_commands import ApproveDelivery, RejectDelivery
from app.application.use_cases.execution_commands import (
    ApproveExecution,
    CancelExecution,
    CreateExecution,
    PrepareExecution,
)
from app.application.use_cases.execution_queries import GetExecution, ListExecutions
from app.application.use_cases.run_status_queries import GetExecutionRunStatus
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission
from app.domain.exceptions import AuthorizationError, DomainValidationError

router = APIRouter(prefix="/executions", tags=["executions"])


@router.post(
    "",
    response_model=ExecutionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_execution(
    payload: CreateExecutionRequest,
    use_case: Annotated[CreateExecution, Depends(get_create_execution)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.CREATE_EXECUTION))
    ],
) -> ExecutionResponse:
    """Registra una ejecución. **No crea el workspace ni escribe en el repositorio.**

    El servidor recalcula el plan a partir de `work_request_id`, `description` y
    `project_hint`, y comprueba que su huella coincide con `plan_fingerprint`.

    - 409 si la huella no coincide, si el plan resulta bloqueado, o si ya existe
      una ejecución para esa petición.
    - La ejecución nace en `pending_approval` si el plan exige aprobación humana,
      y en `ready` si no.
    - `unblocked=true` (desbloqueo por administrador, ADR 0016) exige el permiso
      `unblock:plan` y una justificación escrita; sin ambos, 403/422.
    """
    if payload.unblocked:
        if not principal.has(Permission.UNBLOCK_PLAN):
            raise AuthorizationError(
                "Desbloquear un plan es un acto de administración: requiere 'unblock:plan'."
            )
        if not (payload.unblock_justification or "").strip():
            raise DomainValidationError(
                "Un desbloqueo por administrador exige una justificación escrita."
            )

    # Publicación automática (ADR 0022): decidir por adelantado que la tarea se
    # publique sola es ejercer la entrega — exige su permiso.
    if payload.auto_publish and not principal.has(Permission.RUN_DELIVERY):
        raise AuthorizationError(
            "La publicación automática requiere el permiso de entrega ('run:delivery')."
        )

    execution = use_case.execute(
        work_request_id=payload.work_request_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        # La autoría sale de la credencial, no del cuerpo de la petición.
        created_by=principal.principal_id,
        unblocked=payload.unblocked,
        visual=payload.visual,
        research=payload.research,
        auto_publish=payload.auto_publish,
    )
    return ExecutionResponse.from_entity(execution)


@router.get(
    "",
    response_model=ExecutionListResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def list_executions(
    use_case: Annotated[ListExecutions, Depends(get_list_executions)],
) -> ExecutionListResponse:
    return ExecutionListResponse(
        executions=[ExecutionResponse.from_entity(e) for e in use_case.execute()]
    )


@router.get(
    "/{execution_id}",
    response_model=ExecutionResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def get_execution_detail(
    execution_id: str,
    use_case: Annotated[GetExecution, Depends(get_execution)],
) -> ExecutionResponse:
    return ExecutionResponse.from_entity(use_case.execute(execution_id))


@router.get(
    "/{execution_id}/run-status",
    response_model=RunStatusResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def execution_run_status(
    execution_id: str,
    use_case: Annotated[GetExecutionRunStatus, Depends(get_execution_run_status)],
) -> RunStatusResponse:
    """Estado agregado para seguimiento: una única fase, sin combinar tres endpoints.

    Combina esta ejecución, su ejecución de agente más reciente y su última
    entrega (si las hay) en una fase de un vocabulario cerrado —`pending`,
    `waiting_approval`, `preparing_workspace`, `running_agent`, `verifying`,
    `committing`, `publishing_branch`, `opening_pull_request`, `completed` o
    `failed`— pensada para sondearse periódicamente desde la interfaz. 404 si
    la ejecución no existe.
    """
    return RunStatusResponse.from_entity(use_case.execute(execution_id))


@router.post("/{execution_id}/approve", response_model=ExecutionResponse)
def approve_execution(
    execution_id: str,
    use_case: Annotated[ApproveExecution, Depends(get_approve_execution)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.APPROVE_EXECUTION))
    ],
    # Sin valor por defecto propio: None es opcional de por sí, así que la
    # ausencia de cuerpo nunca produce 422 antes de comprobar permiso o
    # existencia de la ejecución.
    payload: ApproveExecutionRequest | None = None,
) -> ExecutionResponse:
    """Aprobación humana previa. Solo desde `pending_approval`.

    Riesgo medio: confirmación simple, basta con invocar el endpoint (ya
    restringido a administración). Riesgo alto: aprobación reforzada —
    `confirmed=true` y `confirmation_phrase` con la frase exacta de
    aprobación; si no coinciden, 409.

    `approved_by` sale de la credencial autenticada: nadie puede atribuir una
    aprobación a otra persona.
    """
    cuerpo = payload if payload is not None else ApproveExecutionRequest()
    return ExecutionResponse.from_entity(
        use_case.execute(
            execution_id,
            approved_by=principal.principal_id,
            confirmed=cuerpo.confirmed,
            confirmation_phrase=cuerpo.confirmation_phrase,
        )
    )


@router.post("/{execution_id}/prepare", response_model=ExecutionResponse)
def prepare_execution(
    execution_id: str,
    use_case: Annotated[PrepareExecution, Depends(get_prepare_execution)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.PREPARE_EXECUTION))
    ],
) -> ExecutionResponse:
    """Crea el workspace de la ejecución. Solo desde `ready`.

    Es el único punto del motor que escribe fuera de su propio registro, y lo
    hace a través del Workspace Manager. Sigue sin ejecutarse nada dentro del
    workspace.

    Si la creación falla, la ejecución queda en `failed` y se responde 409 con un
    mensaje nuestro: ni stderr de git, ni rutas.
    """
    return ExecutionResponse.from_entity(
        use_case.execute(execution_id, prepared_by=principal.principal_id)
    )


@router.post("/{execution_id}/cancel", response_model=ExecutionResponse)
def cancel_execution(
    execution_id: str,
    use_case: Annotated[CancelExecution, Depends(get_cancel_execution)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.CANCEL_EXECUTION))
    ],
) -> ExecutionResponse:
    """Cancela antes de que se modifique una sola línea de código.

    **Nunca elimina el workspace ni la rama.** Si la ejecución estaba preparada,
    la respuesta incluye `workspace_id` y un aviso, para que un admin decida
    después qué hacer con él.
    """
    return ExecutionResponse.from_entity(
        use_case.execute(execution_id, cancelled_by=principal.principal_id)
    )


@router.post("/{execution_id}/approve-delivery", response_model=DeliveryDecisionResponse)
async def approve_delivery(
    execution_id: str,
    use_case: Annotated[ApproveDelivery, Depends(get_approve_delivery)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_DELIVERY))
    ],
) -> DeliveryDecisionResponse:
    """Aprobación de un clic (ADR 0017): fusiona el Pull Request y, si es la fábrica,
    encadena el autodespliegue.

    Solo administración (`run:delivery`). La ejecución debe estar
    `awaiting_approval` con un Pull Request abierto; si no, 409.
    """
    decision = await use_case.execute(execution_id, approved_by=principal.principal_id)
    return DeliveryDecisionResponse.from_decision(decision)


@router.post("/{execution_id}/reject-delivery", response_model=ExecutionResponse)
async def reject_delivery(
    execution_id: str,
    payload: RejectDeliveryRequest,
    use_case: Annotated[RejectDelivery, Depends(get_reject_delivery)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_DELIVERY))
    ],
) -> ExecutionResponse:
    """Rechazo con motivo (ADR 0017): cierra el Pull Request con el motivo como
    comentario y marca la ejecución rechazada. Solo administración."""
    from app.domain.entities.execution import Execution

    record = await use_case.execute(
        execution_id, reason=payload.reason, rejected_by=principal.principal_id
    )
    return ExecutionResponse.from_entity(Execution(record=record))
