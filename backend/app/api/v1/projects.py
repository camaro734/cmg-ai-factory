"""Consulta del catálogo de proyectos.

Ninguna respuesta expone `local_path`, `workspace_path` ni la URL del
repositorio: son datos de la máquina, no del dominio del cliente de la API.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_list_projects,
    get_project,
    get_project_commands,
    get_repository_status,
)
from app.api.security import require_permission
from app.api.v1.schemas import (
    ProjectCommandsResponse,
    ProjectDetailResponse,
    ProjectListResponse,
    ProjectSummaryResponse,
    RepositoryStatusResponse,
)
from app.application.use_cases.project_queries import (
    GetProject,
    GetProjectCommands,
    GetRepositoryStatus,
    ListProjects,
)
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
        projects=[ProjectSummaryResponse.from_entity(p) for p in use_case.execute()]
    )


@router.get(
    "/{project_key}",
    response_model=ProjectDetailResponse,
    dependencies=[Depends(require_permission(Permission.READ_PROJECTS))],
)
def get_project_detail(
    project_key: str,
    use_case: Annotated[GetProject, Depends(get_project)],
) -> ProjectDetailResponse:
    return ProjectDetailResponse.from_entity(use_case.execute(project_key))


@router.get(
    "/{project_key}/status",
    response_model=RepositoryStatusResponse,
    dependencies=[Depends(require_permission(Permission.READ_PROJECT_STATUS))],
)
def get_status(
    project_key: str,
    use_case: Annotated[GetRepositoryStatus, Depends(get_repository_status)],
) -> RepositoryStatusResponse:
    return RepositoryStatusResponse.from_entity(use_case.execute(project_key))


@router.get(
    "/{project_key}/commands",
    response_model=ProjectCommandsResponse,
    dependencies=[Depends(require_permission(Permission.READ_PROJECT_COMMANDS))],
)
def get_commands(
    project_key: str,
    use_case: Annotated[GetProjectCommands, Depends(get_project_commands)],
) -> ProjectCommandsResponse:
    """Devuelve los comandos declarados. NO ejecuta ninguno."""
    key, commands = use_case.execute(project_key)
    return ProjectCommandsResponse.from_entity(key, commands)
