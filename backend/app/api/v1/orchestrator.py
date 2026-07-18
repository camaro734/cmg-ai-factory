"""Endpoint de planificación del Orchestrator.

Devuelve un plan; no ejecuta nada. Un plan bloqueado se devuelve con 200: el
bloqueo es el resultado legítimo del análisis, no un error de la petición, y
así queda registrado y auditable.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_plan_work_request
from app.api.security import require_permission
from app.api.v1.schemas import ExecutionPlanResponse, PlanRequest
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.role import Permission
from app.domain.entities.work_request import WorkRequest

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
    )
    return ExecutionPlanResponse.from_entity(use_case.execute(request))
