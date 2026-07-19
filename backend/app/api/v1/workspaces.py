"""Gestión de zonas de trabajo aisladas (Git worktrees).

Primer conjunto de endpoints de la plataforma que **escribe**. Por eso crear y
eliminar exigen rol `admin`, y consultar se queda en `operator`.

Ninguna respuesta incluye rutas absolutas (ADR 0006). Lo que aquí ocurre es
estrictamente local: no hay fetch, ni pull, ni push, ni Pull Requests, ni
ejecución de código (ADR 0007).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    get_create_workspace,
    get_list_workspaces,
    get_remove_workspace,
    get_workspace,
)
from app.api.security import require_permission
from app.api.v1.schemas import (
    CreateWorkspaceRequest,
    WorkspaceListResponse,
    WorkspaceResponse,
)
from app.application.use_cases.workspace_commands import CreateWorkspace, RemoveWorkspace
from app.application.use_cases.workspace_queries import GetWorkspace, ListWorkspaces
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_workspace(
    payload: CreateWorkspaceRequest,
    use_case: Annotated[CreateWorkspace, Depends(get_create_workspace)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.CREATE_WORKSPACE))
    ],
) -> WorkspaceResponse:
    """Crea un worktree aislado con una rama `ai/*` nueva.

    No ejecuta nada dentro del workspace: solo lo prepara.
    """
    workspace = use_case.execute(
        project_key=payload.project_key.value,
        branch=payload.branch,
        # La autoría sale de la credencial, no del cuerpo de la petición.
        created_by=principal.principal_id,
    )
    return WorkspaceResponse.from_entity(workspace)


@router.get(
    "",
    response_model=WorkspaceListResponse,
    dependencies=[Depends(require_permission(Permission.READ_WORKSPACES))],
)
def list_workspaces(
    use_case: Annotated[ListWorkspaces, Depends(get_list_workspaces)],
) -> WorkspaceListResponse:
    """Solo workspaces gestionados por la fábrica. Un worktree ajeno no aparece."""
    return WorkspaceListResponse(
        workspaces=[WorkspaceResponse.from_entity(w) for w in use_case.execute()]
    )


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    dependencies=[Depends(require_permission(Permission.READ_WORKSPACES))],
)
def get_workspace_detail(
    workspace_id: str,
    use_case: Annotated[GetWorkspace, Depends(get_workspace)],
) -> WorkspaceResponse:
    return WorkspaceResponse.from_entity(use_case.execute(workspace_id))


@router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_permission(Permission.DELETE_WORKSPACE))],
)
def remove_workspace(
    workspace_id: str,
    use_case: Annotated[RemoveWorkspace, Depends(get_remove_workspace)],
) -> None:
    """Elimina el worktree. **La rama se conserva.**

    Devuelve 409 si el workspace tiene cambios, ficheros sin seguimiento, o no
    consta como gestionado por la fábrica.
    """
    use_case.execute(workspace_id)
