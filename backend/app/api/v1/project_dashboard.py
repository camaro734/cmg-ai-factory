"""Endpoints de dashboard por proyecto: PRs, verificaciones y actividad.

Estos endpoints agregan datos de los registros de pipeline y ejecución para
exponerlos por proyecto. No ejecutan nada: solo leen el almacén persistido.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import (
    get_execution_registry,
    get_pipeline_registry,
    get_project,
)
from app.api.security import require_permission
from app.application.use_cases.project_queries import GetProject
from app.domain.entities.role import Permission
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.pipeline_registry import PipelineRegistry

router = APIRouter(prefix="/projects", tags=["project-dashboard"])


# --- Schemas de respuesta ---------------------------------------------------


class ProjectPullRequestItem(BaseModel):
    number: int
    url: str
    title: str
    branch: str
    execution_id: str
    opened_at: datetime | None


class ProjectPullsResponse(BaseModel):
    project_key: str
    pull_requests: list[ProjectPullRequestItem]


class VerificationItem(BaseModel):
    name: str
    status: str
    exit_code: int | None


class ProjectChecksResponse(BaseModel):
    project_key: str
    pipeline_execution_id: str | None
    pipeline_status: str | None
    updated_at: datetime | None
    verifications: list[VerificationItem]


class ActivityItem(BaseModel):
    execution_id: str
    branch: str
    status: str
    created_at: datetime
    updated_at: datetime


class ProjectActivityResponse(BaseModel):
    project_key: str
    executions: list[ActivityItem]


# --- Endpoints --------------------------------------------------------------


@router.get(
    "/{project_key}/pulls",
    response_model=ProjectPullsResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def list_project_pulls(
    project_key: str,
    get_proj: Annotated[GetProject, Depends(get_project)],
    pipelines: Annotated[PipelineRegistry, Depends(get_pipeline_registry)],
) -> ProjectPullsResponse:
    """PRs abiertos por la fábrica para este proyecto, leídos del historial de pipelines."""
    get_proj.execute(project_key)

    items: list[ProjectPullRequestItem] = []
    for pipeline in pipelines.list_all():
        if pipeline.project_key != project_key:
            continue
        if pipeline.pull_request is None:
            continue
        items.append(
            ProjectPullRequestItem(
                number=pipeline.pull_request.number,
                url=pipeline.pull_request.url,
                title=pipeline.pull_request.title,
                branch=pipeline.pull_request.branch,
                execution_id=pipeline.execution_id,
                opened_at=pipeline.finished_at,
            )
        )

    _epoch = datetime(1970, 1, 1, tzinfo=UTC)
    items.sort(key=lambda x: x.opened_at or _epoch, reverse=True)
    return ProjectPullsResponse(project_key=project_key, pull_requests=items)


@router.get(
    "/{project_key}/checks",
    response_model=ProjectChecksResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def get_project_checks(
    project_key: str,
    get_proj: Annotated[GetProject, Depends(get_project)],
    pipelines: Annotated[PipelineRegistry, Depends(get_pipeline_registry)],
) -> ProjectChecksResponse:
    """Resultado de las últimas verificaciones del pipeline más reciente del proyecto."""
    get_proj.execute(project_key)

    candidates = [p for p in pipelines.list_all() if p.project_key == project_key]
    if not candidates:
        return ProjectChecksResponse(
            project_key=project_key,
            pipeline_execution_id=None,
            pipeline_status=None,
            updated_at=None,
            verifications=[],
        )

    latest = max(candidates, key=lambda p: p.updated_at)
    return ProjectChecksResponse(
        project_key=project_key,
        pipeline_execution_id=latest.execution_id,
        pipeline_status=latest.status.value,
        updated_at=latest.updated_at,
        verifications=[
            VerificationItem(name=v.name, status=v.status, exit_code=v.exit_code)
            for v in latest.verifications
        ],
    )


@router.get(
    "/{project_key}/activity",
    response_model=ProjectActivityResponse,
    dependencies=[Depends(require_permission(Permission.READ_EXECUTIONS))],
)
def get_project_activity(
    project_key: str,
    get_proj: Annotated[GetProject, Depends(get_project)],
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
) -> ProjectActivityResponse:
    """Ejecuciones recientes de la fábrica para este proyecto (máximo 20)."""
    get_proj.execute(project_key)

    records = [r for r in executions.list_all() if r.project_key == project_key]
    records.sort(key=lambda r: r.updated_at, reverse=True)

    return ProjectActivityResponse(
        project_key=project_key,
        executions=[
            ActivityItem(
                execution_id=record.execution_id.value,
                branch=record.branch.value,
                status=record.status.value,
                created_at=record.created_at,
                updated_at=record.updated_at,
            )
            for record in records[:20]
        ],
    )
