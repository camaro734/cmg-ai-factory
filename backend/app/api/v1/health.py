"""Health check.

PÚBLICO y deliberadamente escueto. Lo consume el healthcheck de Docker, así que
exigirle credenciales obligaría a meter una API key en docker-compose.yml.

A cambio no revela nada: la versión y el entorno viven en GET /api/v1/status,
que sí requiere autenticación. Quien sondee el puerto sin credenciales solo
averigua que hay algo escuchando.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")
