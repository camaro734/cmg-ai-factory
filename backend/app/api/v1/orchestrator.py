"""Endpoints de planificación del Orchestrator.

`POST /plan` devuelve un plan; no ejecuta nada. Un plan bloqueado se devuelve con
200: el bloqueo es el resultado legítimo del análisis, no un error de la
petición, y así queda registrado y auditable.

`POST /refine` es el paso previo y opcional: el CTO analiza la petición y decide
si está lista, si necesita aclaraciones o si es inviable (ADR 0013). Nunca
persiste nada y nunca bloquea: si el proveedor del CTO no está configurado,
degrada a `unavailable` y el cliente planifica directo.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_apply_resolution,
    get_plan_work_request,
    get_refine_request,
    get_resolve_block,
)
from app.api.security import require_permission
from app.api.v1.schemas import (
    AppliedResolutionResponse,
    ApplyResolutionRequest,
    BlockResolutionResponse,
    ExecutionPlanResponse,
    PlanRequest,
    RefineRequestSchema,
    RefineResponse,
    ResolveBlockRequest,
)
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.application.use_cases.refine_request import RefineRequest
from app.application.use_cases.resolve_block import ApplyResolution, ResolveBlock
from app.core.exceptions import NotImplementedAdapterError
from app.core.logging import get_logger
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.role_agent import RefinementAnswer

logger = get_logger(__name__)

router = APIRouter(prefix="/orchestrator", tags=["orchestrator"])


@router.post(
    "/plan",
    response_model=ExecutionPlanResponse,
    dependencies=[Depends(require_permission(Permission.CREATE_PLAN))],
)
def plan(
    payload: PlanRequest,
    use_case: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
) -> ExecutionPlanResponse:
    request = WorkRequest(
        id=payload.request_id or str(uuid.uuid4()),
        description=payload.description,
        project_hint=payload.project_hint,
        visual_override=payload.visual,
        research_override=payload.research,
    )
    return ExecutionPlanResponse.from_entity(use_case.execute(request))


@router.post(
    "/refine",
    response_model=RefineResponse,
    dependencies=[Depends(require_permission(Permission.CREATE_PLAN))],
)
async def refine(
    payload: RefineRequestSchema,
    use_case: Annotated[RefineRequest, Depends(get_refine_request)],
) -> RefineResponse:
    """Analiza la petición con el CTO antes de planificar. Nunca bloquea.

    Si el proveedor del CTO no está configurado (`NotImplementedAdapterError`),
    se responde 200 con `outcome="unavailable"`: es una degradación esperada, no
    un fallo, y el cliente sigue a planificar directo. Un JSON inválido del
    modelo tras el reintento sí es un error del agente (`RoleAgentError`) y
    burbujea a un 500; el cliente también degrada al no recibir 200.
    """
    request = WorkRequest(
        id=payload.request_id or str(uuid.uuid4()),
        description=payload.description,
        project_hint=payload.project_hint,
    )
    previous_answers = tuple(
        RefinementAnswer(question=a.question, answer=a.answer) for a in payload.answers
    )

    try:
        refinement = await use_case.execute(request, previous_answers=previous_answers)
    except NotImplementedAdapterError:
        # El proveedor del CTO no está configurado: no es un fallo, es que el
        # refinamiento no está disponible en esta instancia. Se degrada limpio.
        logger.info("refinamiento_no_disponible", work_request_id=request.id)
        return RefineResponse.unavailable()

    return RefineResponse.from_refinement(refinement)


@router.post(
    "/resolve-block",
    response_model=BlockResolutionResponse,
)
async def resolve_block(
    payload: ResolveBlockRequest,
    use_case: Annotated[ResolveBlock, Depends(get_resolve_block)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.UNBLOCK_PLAN))
    ],
) -> BlockResolutionResponse:
    """Resolución asistida de un plan bloqueado (ADR 0016). Solo administración.

    - 409 si la petición no está bloqueada (no hay nada que resolver).
    - 200 con el motivo en lenguaje de negocio y entre 1 y 3 opciones. Una
      mutación de secretos nunca ofrece 'desbloquear tal cual', lo proponga o no
      el agente: el dominio lo impone. Si el agente no está disponible, se degrada
      a una resolución determinista para no dejar al administrador sin salida.
    """
    request = WorkRequest(
        id=str(uuid.uuid4()),
        description=payload.description,
        project_hint=payload.project_hint,
    )
    resolution = await use_case.execute(request, actor=principal.principal_id)
    return BlockResolutionResponse.from_entity(resolution)


@router.post(
    "/resolve-block/apply",
    response_model=AppliedResolutionResponse,
)
def apply_resolution(
    payload: ApplyResolutionRequest,
    use_case: Annotated[ApplyResolution, Depends(get_apply_resolution)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.UNBLOCK_PLAN))
    ],
) -> AppliedResolutionResponse:
    """Aplica la opción elegida: desbloqueo, reformulación o troceo (ADR 0016).

    Devuelve el plan ejecutable resultante (o ninguno, si se mantiene el bloqueo)
    y lo audita. No lanza el pipeline: el flujo de ejecución de siempre lo arranca
    con el plan devuelto. Una mutación de secretos con opción 'desbloquear tal
    cual' se rechaza con 409: la categoría (a) es innegociable.
    """
    request = WorkRequest(
        id=str(uuid.uuid4()),
        description=payload.description,
        project_hint=payload.project_hint,
    )
    applied = use_case.execute(
        request,
        payload.option.to_entity(),
        actor=principal.principal_id,
        options_offered=tuple(o.value for o in payload.options_offered),
    )
    return AppliedResolutionResponse.from_entity(applied)
