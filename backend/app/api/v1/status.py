"""Estado detallado de la instancia.

Requiere autenticación (heredada del router de /api/v1) y está permitido a
cualquier rol: viewer, operator y admin.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_settings
from app.api.v1.schemas import StatusResponse
from app.core.config import Settings

router = APIRouter(tags=["status"])


@router.get("/status", response_model=StatusResponse)
def status(settings: Annotated[Settings, Depends(get_settings)]) -> StatusResponse:
    return StatusResponse(
        status="ok",
        version=settings.version,
        environment=settings.environment,
    )
