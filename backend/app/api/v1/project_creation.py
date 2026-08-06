"""Creación de proyectos nuevos desde cero: scaffold + repositorio remoto.

El repositorio remoto se crea leyendo la sesión de `gh` que un administrador
preparó en el servidor para la Entrega (ADR 0011): la misma credencial de
solo lectura, nunca creada, modificada ni borrada desde aquí, y que no vuelve
en ninguna respuesta ni log.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_create_project,
    get_list_project_creations,
    get_new_project_config,
)
from app.api.security import require_permission
from app.api.v1.project_creation_schemas import (
    CreateProjectRequest,
    NewProjectConfigResponse,
    ProjectCreationListResponse,
    ScaffoldedProjectResponse,
)
from app.application.use_cases.project_creation_commands import (
    CreateProject,
    ListProjectCreations,
)
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(prefix="/projects/new", tags=["project-creation"])


@router.get("/config", response_model=NewProjectConfigResponse)
def get_config(
    config: Annotated[NewProjectConfigResponse, Depends(get_new_project_config)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.READ_PROJECT_CREATIONS))
    ],
) -> NewProjectConfigResponse:
    return config


@router.get("", response_model=ProjectCreationListResponse)
def list_creations(
    use_case: Annotated[ListProjectCreations, Depends(get_list_project_creations)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.READ_PROJECT_CREATIONS))
    ],
) -> ProjectCreationListResponse:
    return ProjectCreationListResponse(
        projects=[ScaffoldedProjectResponse.from_entity(p) for p in use_case.execute()]
    )


@router.post("", response_model=ScaffoldedProjectResponse)
async def create_project(
    payload: CreateProjectRequest,
    use_case: Annotated[CreateProject, Depends(get_create_project)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.CREATE_PROJECT))
    ],
) -> ScaffoldedProjectResponse:
    """Genera el scaffold y, si el cofre tiene sesión disponible, el repositorio.

    - 422 si el slug/nombre no cumplen el formato exigido.
    - 409 si el slug ya se usó antes, o si ya existe un directorio de scaffold
      con ese nombre.

    Si el repositorio remoto no se puede crear (cofre sin sesión, nombre ya
    tomado en la organización...), la respuesta sigue siendo 200: el scaffold
    local se genera igual y el aviso queda en `warnings`.
    """
    project = await use_case.execute(payload.to_domain(), requested_by=principal.principal_id)
    return ScaffoldedProjectResponse.from_entity(project)
