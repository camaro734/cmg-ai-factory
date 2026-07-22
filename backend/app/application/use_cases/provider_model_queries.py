"""Listado de modelos disponibles de un proveedor (ADR 0018).

Alimenta el selector de modelos vivo. Usa la credencial del cofre —de forma
interna, como la prueba de conexión— para preguntar a la API del proveedor qué
modelos ofrece. **Degrada con elegancia**: si el proveedor no está activo, no
tiene credencial, o la llamada falla, devuelve `available=False` con una lista
vacía, para que el frontend caiga a un campo de texto libre. La credencial nunca
sale de aquí ni aparece en la respuesta.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import CredentialVault, CredentialVaultError
from app.domain.ports.provider_model_catalog import (
    ModelInfo,
    ProviderModelCatalog,
    ProviderModelCatalogError,
)

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ProviderModelsView:
    """`available=False` significa "no se pudo listar": el frontend usa texto
    libre. Nunca lleva nada sensible."""

    available: bool
    models: tuple[ModelInfo, ...]


_UNAVAILABLE = ProviderModelsView(available=False, models=())


class ListProviderModels:
    def __init__(
        self,
        catalog: ProviderModelCatalog,
        registry: AIProviderRegistry,
        vault: CredentialVault,
    ) -> None:
        self._catalog = catalog
        self._registry = registry
        self._vault = vault

    async def execute(self, provider_id: AIProviderId) -> ProviderModelsView:
        entry = self._registry.get(provider_id)
        if entry is None or not entry.enabled:
            return _UNAVAILABLE
        if not self._vault.metadata(provider_id).has_credential:
            return _UNAVAILABLE

        try:
            credential = self._vault.read(provider_id)
        except CredentialVaultError:
            return _UNAVAILABLE
        if credential is None:
            return _UNAVAILABLE

        try:
            models = await self._catalog.list_models(
                provider_id,
                credential=credential,
                base_url=entry.base_url,
                timeout_seconds=entry.timeout_seconds,
            )
        except ProviderModelCatalogError:
            # Ya se registró el tipo de fallo en el adaptador; aquí solo degradamos.
            return _UNAVAILABLE

        return ProviderModelsView(available=True, models=models)
