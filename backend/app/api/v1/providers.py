"""Selector de modelos vivo (ADR 0018).

`GET /providers/{id}/models` lista los modelos que ofrece un proveedor
consultando su API real con la credencial del cofre. Exclusivo de administración,
igual que el resto de operaciones que tocan la credencial (probar conexión). La
respuesta se degrada con elegancia: `available=false` si el proveedor no está
activo o la llamada falla, para que el frontend caiga a texto libre. Nunca
devuelve la credencial ni el cuerpo de la respuesta del proveedor.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_list_provider_models
from app.api.security import require_permission
from app.api.v1.schemas import ProviderModelsResponse
from app.application.use_cases.provider_model_queries import ListProviderModels
from app.domain.entities.ai_provider import AIProviderId
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("/{provider_id}/models", response_model=ProviderModelsResponse)
async def list_provider_models(
    provider_id: AIProviderId,
    use_case: Annotated[ListProviderModels, Depends(get_list_provider_models)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.MANAGE_AI_PROVIDERS))
    ],
) -> ProviderModelsResponse:
    return ProviderModelsResponse.from_view(await use_case.execute(provider_id))
