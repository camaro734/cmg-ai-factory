"""Proyectos gestionados (datos estáticos de config/projects.yaml)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_list_projects
from app.api.security import require_permission
from app.api.v1.schemas import ProjectListResponse, ProjectResponse
from app.application.use_cases.list_projects import ListProjects
from app.domain.entities.role import Permission

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get(
    "",
    response_model=ProjectListResponse,
    dependencies=[Depends(require_permission(Permission.READ_PROJECTS))],
)
def list_projects(
    use_case: Annotated[ListProjects, Depends(get_list_projects)],
) -> ProjectListResponse:
    return ProjectListResponse(
        projects=[ProjectResponse.from_entity(p) for p in use_case.execute()]
    )
