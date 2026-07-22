"""Puerto para listar los modelos disponibles de un proveedor (ADR 0018).

Alimenta el selector de modelos vivo del panel de Equipo: dado un proveedor y su
credencial, devuelve los modelos que su API declara. Aísla la aplicación de
`urllib` y del formato de cada proveedor.

### Sobre la credencial y la respuesta del proveedor

La credencial se usa solo para construir la petición saliente; el adaptador
nunca la registra ni la deja escapar en `ProviderModelCatalogError`. El cuerpo de
la respuesta del proveedor tampoco se expone: solo se devuelve la lista
normalizada de modelos.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.domain.entities.ai_provider import AIProviderId


class ProviderModelCatalogError(Exception):
    """No se pudo obtener la lista de modelos del proveedor.

    Motivo genérico y seguro de mostrar: la credencial, el estado HTTP exacto y el
    cuerpo de la respuesta nunca aparecen aquí. El caso de uso lo traduce en una
    respuesta "no disponible" para que el frontend caiga a texto libre.
    """


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Un modelo del proveedor. `display_name` es opcional: muchas APIs
    (compatibles con OpenAI) solo devuelven el identificador."""

    id: str
    display_name: str | None = None


class ProviderModelCatalog(ABC):
    @abstractmethod
    async def list_models(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        timeout_seconds: int,
    ) -> tuple[ModelInfo, ...]:
        """Lista los modelos del proveedor. Lanza `ProviderModelCatalogError` si el
        proveedor no está soportado o la llamada falla."""
