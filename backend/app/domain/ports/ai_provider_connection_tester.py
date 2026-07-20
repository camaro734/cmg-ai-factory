"""Puerto de prueba de conexión de un Proveedor de IA.

Una única interfaz para los quince proveedores de esta fase: el caso de uso no
sabe si detrás hay una API compatible con OpenAI, Anthropic, Google, ElevenLabs
o un proveedor personalizado. Esa decisión vive en infraestructura
(`infrastructure/ai_providers/`), donde un perfil por proveedor describe cómo
autenticar y a qué URL relativa llamar (ver `http_profiles.py`).

Añadir un proveedor nuevo no toca este puerto: se añade su perfil y, si su
esquema de autenticación es distinto de los ya cubiertos, un adaptador nuevo
que implemente este mismo puerto.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.domain.entities.ai_provider import AIProviderId


@dataclass(frozen=True, slots=True)
class ConnectionTestOutcome:
    """Resultado de una prueba. `detail` está siempre redactado: nunca incluye
    la credencial ni el cuerpo de la respuesta del proveedor."""

    success: bool
    detail: str


class ProviderConnectionTester(ABC):
    @abstractmethod
    async def test(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        model: str | None,
        timeout_seconds: int,
    ) -> ConnectionTestOutcome: ...
