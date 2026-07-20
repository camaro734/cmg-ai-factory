"""Administración de Proveedores de IA. Exclusivo de administración.

Ningún endpoint de este router devuelve una credencial: los schemas de
respuesta (`AIProviderResponse`) no tienen campo para ella. `POST .../test`
tampoco la acepta: siempre usa la que ya está guardada en el cofre.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_get_ai_provider,
    get_list_ai_providers,
    get_remove_ai_provider_credential,
    get_set_ai_provider_credential,
    get_test_ai_provider_connection,
    get_update_ai_provider_settings,
)
from app.api.security import require_permission
from app.api.v1.schemas import (
    AIProviderListResponse,
    AIProviderResponse,
    SetAIProviderCredentialRequest,
    UpdateAIProviderSettingsRequest,
)
from app.application.use_cases.ai_provider_commands import (
    RemoveAIProviderCredential,
    SetAIProviderCredential,
    TestAIProviderConnection,
    UpdateAIProviderSettings,
)
from app.application.use_cases.ai_provider_queries import GetAIProvider, ListAIProviders
from app.domain.entities.ai_provider import AIProviderId
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(prefix="/admin/ai-providers", tags=["ai-providers"])


@router.get("", response_model=AIProviderListResponse)
async def list_ai_providers(
    use_case: Annotated[ListAIProviders, Depends(get_list_ai_providers)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.READ_AI_PROVIDERS))
    ],
) -> AIProviderListResponse:
    return AIProviderListResponse(
        providers=[AIProviderResponse.from_entity(settings) for settings in use_case.execute()]
    )


@router.get("/{provider_id}", response_model=AIProviderResponse)
async def get_ai_provider(
    provider_id: AIProviderId,
    use_case: Annotated[GetAIProvider, Depends(get_get_ai_provider)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.READ_AI_PROVIDERS))
    ],
) -> AIProviderResponse:
    return AIProviderResponse.from_entity(use_case.execute(provider_id))


@router.put("/{provider_id}", response_model=AIProviderResponse)
async def update_ai_provider_settings(
    provider_id: AIProviderId,
    payload: UpdateAIProviderSettingsRequest,
    use_case: Annotated[UpdateAIProviderSettings, Depends(get_update_ai_provider_settings)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.MANAGE_AI_PROVIDERS))
    ],
) -> AIProviderResponse:
    settings = use_case.execute(
        provider_id,
        enabled=payload.enabled,
        display_name=payload.display_name,
        base_url=payload.base_url,
        default_model=payload.default_model,
        default_voice_id=payload.default_voice_id,
        default_voice_model=payload.default_voice_model,
        timeout_seconds=payload.timeout_seconds,
        max_retries=payload.max_retries,
        actor=principal.principal_id,
    )
    return AIProviderResponse.from_entity(settings)


@router.put("/{provider_id}/credential", response_model=AIProviderResponse)
async def set_ai_provider_credential(
    provider_id: AIProviderId,
    payload: SetAIProviderCredentialRequest,
    use_case: Annotated[SetAIProviderCredential, Depends(get_set_ai_provider_credential)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.MANAGE_AI_PROVIDERS))
    ],
) -> AIProviderResponse:
    settings = use_case.execute(provider_id, secret=payload.secret, actor=principal.principal_id)
    return AIProviderResponse.from_entity(settings)


@router.delete("/{provider_id}/credential", response_model=AIProviderResponse)
async def remove_ai_provider_credential(
    provider_id: AIProviderId,
    use_case: Annotated[RemoveAIProviderCredential, Depends(get_remove_ai_provider_credential)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.MANAGE_AI_PROVIDERS))
    ],
) -> AIProviderResponse:
    settings = use_case.execute(provider_id, actor=principal.principal_id)
    return AIProviderResponse.from_entity(settings)


@router.post("/{provider_id}/test", response_model=AIProviderResponse)
async def test_ai_provider_connection(
    provider_id: AIProviderId,
    use_case: Annotated[TestAIProviderConnection, Depends(get_test_ai_provider_connection)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.MANAGE_AI_PROVIDERS))
    ],
) -> AIProviderResponse:
    settings = await use_case.execute(provider_id, actor=principal.principal_id)
    return AIProviderResponse.from_entity(settings)
