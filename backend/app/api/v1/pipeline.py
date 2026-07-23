"""Pipeline del ciclo de vida completo (ADR 0014).

Encadena, sobre una ejecución preparada, todas las fases del flujo obligatorio de
`AGENTS.md` y termina en `awaiting_approval`. Corre **en segundo plano**: el
`POST` devuelve `202` con el registro en `running` en cuanto nace, y el estado y
las fases se consultan por `GET`. Nada de peticiones HTTP abiertas durante los
quince minutos del developer.

Lo que estos endpoints **no** hacen: fusionar el Pull Request (solo una persona,
`awaiting_approval` es terminal), sacar capacidades de escritura a ningún agente
de rol, ni entregar nada si `AFA_DELIVERY_ENABLED` está desactivado (el pipeline
termina igualmente en `awaiting_approval`, sin efectos externos).

Lanzar el pipeline es de `admin` (permiso `run:agent`); consultar su estado, de
`operator` en adelante (permiso `read:executions`). Ninguna respuesta incluye
rutas absolutas, el diff, el prompt ni la descripción de la petición.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import get_pipeline, get_run_pipeline
from app.api.security import require_permission
from app.api.v1.schemas import (
    DesignChangesRequest,
    PipelineResponse,
    ResearchChangesRequest,
    RunPipelineRequest,
)
from app.application.use_cases.pipeline_commands import RunPipeline
from app.application.use_cases.pipeline_queries import GetPipeline
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(tags=["pipeline"])


@router.post(
    "/executions/{execution_id}/pipeline",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_pipeline(
    execution_id: str,
    payload: RunPipelineRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Lanza el pipeline en segundo plano: responde en cuanto el registro nace.

    - 404 si la ejecución no existe.
    - 409 si la ejecución no está en `prepared`, si su workspace no está
      gestionado o no supera las comprobaciones de contención, si la descripción
      o la huella no coinciden con las de la ejecución, si el catálogo no declara
      un modelo de Anthropic para el developer, si ya hay un comando/agente/entrega
      o un pipeline en curso, o si el lanzamiento en segundo plano no está
      activado en esta instancia.
    - 422 si el proyecto no declara `modify_code` o si la descripción no cumple
      los límites de forma.
    - 202 con el registro del pipeline en `status: "running"`. El desenlace se
      consulta con `GET /executions/{execution_id}/pipeline`.

    `requested_by` sale de la credencial autenticada, no del cuerpo.
    """
    record = use_case.start(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/pipeline/research/approve",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def approve_research(
    execution_id: str,
    payload: RunPipelineRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Aprueba el informe de investigación y reanuda el pipeline (ADR 0020).

    - 409 si la ejecución no está esperando la aprobación de una investigación,
      si no hay informe, o si ya hay un pipeline/agente en curso.
    - 202 con el registro en `status: "running"`: el informe aprobado viaja como
      contexto al Diseñador (si la tarea es visual) y al developer, delimitado
      como material externo no confiable.
    """
    record = use_case.approve_research(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/pipeline/research/changes",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def request_more_research(
    execution_id: str,
    payload: ResearchChangesRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Pide más: el investigador amplía el informe y se vuelve a pausar (ADR 0020).

    - 409 si la ejecución no espera investigación, si se agotaron las rondas
      (`AFA_MAX_RESEARCH_ROUNDS`), o si ya hay un pipeline/agente en curso.
    - 202 con el registro en `running`: el investigador está generando la ronda
      nueva, que volverá a pasar por la auditoría de seguridad.
    """
    record = use_case.request_more_research(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        feedback=payload.feedback,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/pipeline/research/skip",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def skip_research(
    execution_id: str,
    payload: RunPipelineRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Salta la investigación y reanuda el pipeline sin informe (ADR 0020).

    - 409 si la ejecución no espera investigación o si ya hay un pipeline/agente
      en curso.
    - 202 con el registro en `running`: sigue el diseño (tarea visual) o el
      developer, sin informe.
    """
    record = use_case.skip_research(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/pipeline/design/approve",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def approve_design(
    execution_id: str,
    payload: RunPipelineRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Aprueba el mockup actual y reanuda el pipeline desde el developer (ADR 0019).

    - 409 si la ejecución no está esperando la aprobación de un diseño, si no hay
      mockup, o si ya hay un pipeline/agente en curso.
    - 202 con el registro en `status: "running"`: el developer implementa el
      diseño aprobado. El desenlace se consulta con `GET .../pipeline`.
    """
    record = use_case.approve_design(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/pipeline/design/changes",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def request_design_changes(
    execution_id: str,
    payload: DesignChangesRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Pide cambios: el diseñador itera sobre el mockup y se vuelve a pausar (ADR 0019).

    - 409 si la ejecución no espera diseño, si se agotaron las rondas de diseño, o
      si ya hay un pipeline/agente en curso.
    - 202 con el registro en `running`: el diseñador está generando la ronda nueva.
    """
    record = use_case.request_design_changes(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        feedback=payload.feedback,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/pipeline/design/skip",
    response_model=PipelineResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def skip_design(
    execution_id: str,
    payload: RunPipelineRequest,
    use_case: Annotated[RunPipeline, Depends(get_run_pipeline)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> PipelineResponse:
    """Salta el diseño y reanuda el pipeline sin mockup (ADR 0019).

    - 409 si la ejecución no espera diseño o si ya hay un pipeline/agente en curso.
    - 202 con el registro en `running`: el developer implementa sin mockup.
    """
    record = use_case.skip_design(
        execution_id=execution_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return PipelineResponse.from_entity(record)


@router.get(
    "/executions/{execution_id}/pipeline",
    response_model=PipelineResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def get_pipeline_detail(
    execution_id: str,
    use_case: Annotated[GetPipeline, Depends(get_pipeline)],
) -> PipelineResponse:
    """Estado del pipeline de una ejecución: sus fases y la salida tipada de cada una.

    404 si no existe un pipeline para esa ejecución.
    """
    return PipelineResponse.from_entity(use_case.execute(execution_id))
