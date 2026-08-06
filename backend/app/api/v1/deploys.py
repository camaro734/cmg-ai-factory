"""Autodespliegue de la fábrica (ADR 0017).

`POST /deploys` dispara un despliegue de `main` a mano (solo administración);
`GET /deploys/{id}` y `GET /deploys/latest` consultan su estado y sus fases para
sondearlos desde la UI. El despliegue en sí corre en un proceso aparte
(`afa-deploy.service`): estos endpoints solo lo disparan y lo consultan.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_deploy_queries, get_start_deploy
from app.api.security import require_permission
from app.api.v1.schemas import DeployRunResponse
from app.application.use_cases.deploy_commands import StartDeploy
from app.application.use_cases.deploy_queries import GetDeploy
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(prefix="/deploys", tags=["deploys"])


@router.post("", response_model=DeployRunResponse, status_code=status.HTTP_202_ACCEPTED)
def start_deploy(
    use_case: Annotated[StartDeploy, Depends(get_start_deploy)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.DEPLOY_PLATFORM))
    ],
) -> DeployRunResponse:
    """Despliega `main` ahora (solo administración, `deploy:platform`). Responde
    202 con el registro en `running`; el desenlace se sigue con
    `GET /deploys/{id}`."""
    return DeployRunResponse.from_entity(use_case.execute(triggered_by=principal.principal_id))


@router.get(
    "/latest",
    response_model=DeployRunResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def latest_deploy(use_case: Annotated[GetDeploy, Depends(get_deploy_queries)]) -> DeployRunResponse:
    """El despliegue más reciente. 404 si nunca hubo ninguno."""
    record = use_case.latest()
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No hay despliegues.")
    return DeployRunResponse.from_entity(record)


@router.get(
    "/{deploy_id}",
    response_model=DeployRunResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def get_deploy(
    deploy_id: str, use_case: Annotated[GetDeploy, Depends(get_deploy_queries)]
) -> DeployRunResponse:
    return DeployRunResponse.from_entity(use_case.execute(deploy_id))
