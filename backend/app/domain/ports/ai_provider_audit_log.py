"""Puerto de auditoría de cambios sobre Proveedores de IA.

Registra QUIÉN hizo QUÉ y CUÁNDO, nunca el valor de una credencial ni el
cuerpo de una respuesta de proveedor. `AIProviderAuditAction` es un vocabulario
cerrado a propósito: una entrada de auditoría con una acción libre invitaría a
alguien a describir el cambio con detalle y filtrar algo sensible sin querer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.entities.ai_provider import AIProviderId


class AIProviderAuditAction(StrEnum):
    SETTINGS_UPDATED = "settings_updated"
    CREDENTIAL_STORED = "credential_stored"
    CREDENTIAL_ROTATED = "credential_rotated"
    CREDENTIAL_REMOVED = "credential_removed"
    CONNECTION_TESTED = "connection_tested"


@dataclass(frozen=True, slots=True)
class AIProviderAuditEntry:
    occurred_at: datetime
    actor: str
    provider_id: AIProviderId
    action: AIProviderAuditAction
    # Vocabulario cerrado y no sensible: por ejemplo "success" / "failure" para
    # una prueba de conexión, o "enabled" / "disabled" para un cambio de
    # estado. Nunca la credencial, nunca el cuerpo de una respuesta.
    outcome: str


class AIProviderAuditLog(ABC):
    @abstractmethod
    def record(self, entry: AIProviderAuditEntry) -> None: ...

    @abstractmethod
    def list_all(
        self, provider_id: AIProviderId | None = None
    ) -> tuple[AIProviderAuditEntry, ...]: ...
