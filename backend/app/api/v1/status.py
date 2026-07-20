"""Estado detallado de la instancia.

Requiere autenticación (heredada del router de /api/v1) y está permitido a
cualquier rol: viewer, operator y admin.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_settings
from app.api.security import require_principal
from app.api.v1.schemas import MeResponse, StatusResponse
from app.core.config import Settings
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal

router = APIRouter(tags=["status"])


@router.get("/status", response_model=StatusResponse)
def status(settings: Annotated[Settings, Depends(get_settings)]) -> StatusResponse:
    return StatusResponse(
        status="ok",
        version=settings.version,
        environment=settings.environment,
    )


@router.get("/me", response_model=MeResponse)
def me(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
) -> MeResponse:
    """Identidad de la credencial autenticada. Cualquier rol puede consultarla.

    El frontend la usa para decidir si mostrar el botón de aprobación
    reforzada de riesgo alto/crítico: solo si `role == "admin"`.
    """
    return MeResponse(principal_id=principal.principal_id, role=principal.role.value)
