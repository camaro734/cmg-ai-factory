"""Plantilla de equipo (ADR 0018).

`GET /team` es la fuente única de verdad del roster para el frontend: el catálogo
realmente cargado (rol, proveedor, modelo, ejecución), sin la copia estática que
había divergido. `PUT /team/{rol}` reasigna proveedor y modelo de un rol; es
exclusivo de administración y queda auditado en el log de gobernanza.

El `rol` de la ruta se recibe como cadena (no como enum) a propósito: así un rol
inexistente llega al caso de uso y se responde 404 con un mensaje claro, en vez de
un 422 genérico de validación de ruta.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_list_team, get_reassign_team_member
from app.api.security import require_permission
from app.api.v1.schemas import TeamListResponse, TeamMemberResponse, UpdateTeamMemberRequest
from app.application.use_cases.team_commands import ReassignTeamMember
from app.application.use_cases.team_queries import ListTeam
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(prefix="/team", tags=["team"])


@router.get("", response_model=TeamListResponse)
async def list_team(
    use_case: Annotated[ListTeam, Depends(get_list_team)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.READ_TEAM))],
) -> TeamListResponse:
    return TeamListResponse(
        roles=[TeamMemberResponse.from_entity(member) for member in use_case.execute()]
    )


@router.put("/{role}", response_model=TeamMemberResponse)
async def update_team_member(
    role: str,
    payload: UpdateTeamMemberRequest,
    use_case: Annotated[ReassignTeamMember, Depends(get_reassign_team_member)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.MANAGE_TEAM))
    ],
) -> TeamMemberResponse:
    member = use_case.execute(
        role,
        provider=payload.provider,
        model=payload.model,
        actor=principal.principal_id,
    )
    return TeamMemberResponse.from_entity(member)
