"""Puerto del registro de configuración de Proveedores de IA.

Persiste únicamente `AIProviderSettings`: nunca una credencial. El adaptador
por defecto es un fichero JSON por proveedor, fuera del repositorio (ver
`infrastructure/state/json_ai_provider_registry.py`), con el mismo criterio de
escritura atómica y permisos restrictivos que el resto de registros de la
fábrica (workspaces, ejecuciones, etc.).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.ai_provider import AIProviderId, AIProviderSettings


class AIProviderRegistry(ABC):
    @abstractmethod
    def get(self, provider_id: AIProviderId) -> AIProviderSettings | None: ...

    @abstractmethod
    def list_all(self) -> tuple[AIProviderSettings, ...]: ...

    @abstractmethod
    def save(self, settings: AIProviderSettings) -> None: ...
