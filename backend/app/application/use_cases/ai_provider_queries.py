"""Consultas de Proveedores de IA (administración). Solo lectura.

Ambos casos de uso combinan el registro de configuración con el cofre de
credenciales: el registro nunca sabe si hay credencial, el cofre es la única
fuente de verdad para eso (ver `ai_provider_rules.apply_credential_metadata`).
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.domain.entities.ai_provider import (
    AI_PROVIDER_CATALOG,
    AIProviderId,
    AIProviderSettings,
    default_settings,
)
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import CredentialVault
from app.domain.services import ai_provider_rules

SYSTEM_ACTOR = "system"


class ListAIProviders:
    def __init__(self, registry: AIProviderRegistry, vault: CredentialVault) -> None:
        self._registry = registry
        self._vault = vault

    def execute(self) -> tuple[AIProviderSettings, ...]:
        return tuple(
            _resolve(self._registry, self._vault, d.provider_id) for d in AI_PROVIDER_CATALOG
        )


class GetAIProvider:
    def __init__(self, registry: AIProviderRegistry, vault: CredentialVault) -> None:
        self._registry = registry
        self._vault = vault

    def execute(self, provider_id: AIProviderId) -> AIProviderSettings:
        return _resolve(self._registry, self._vault, provider_id)


def _resolve(
    registry: AIProviderRegistry, vault: CredentialVault, provider_id: AIProviderId
) -> AIProviderSettings:
    current = registry.get(provider_id) or default_settings(
        provider_id, now=datetime.now(UTC), actor=SYSTEM_ACTOR
    )
    return ai_provider_rules.apply_credential_metadata(current, vault.metadata(provider_id))
