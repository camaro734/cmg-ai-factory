"""Cofre de credenciales desactivado: sin `AFA_CREDENTIALS_MASTER_KEY`.

Mismo criterio que `GitPublisherStub`/`OpenAIProviderStub`: sin la clave
maestra declarada, este adaptador se monta en su lugar. Consultar el estado no
falla —todos los proveedores aparecen sin credencial—, pero guardar, rotar,
borrar o leer una credencial lanza, para que quien la invoque responda 409 en
vez de cifrar con una clave que no existe.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.credential_vault import (
    CredentialMetadata,
    CredentialVault,
    CredentialVaultError,
)

NOT_CONFIGURED_MESSAGE = (
    "El cofre de credenciales no está configurado en esta instancia "
    "(falta AFA_CREDENTIALS_MASTER_KEY). Contacta con un administrador de la plataforma."
)


class DisabledCredentialVault(CredentialVault):
    def store(self, provider_id: AIProviderId, secret: str, *, now: datetime) -> None:
        raise CredentialVaultError(NOT_CONFIGURED_MESSAGE)

    def read(self, provider_id: AIProviderId) -> str | None:
        raise CredentialVaultError(NOT_CONFIGURED_MESSAGE)

    def metadata(self, provider_id: AIProviderId) -> CredentialMetadata:
        return CredentialMetadata(has_credential=False, updated_at=None)

    def delete(self, provider_id: AIProviderId) -> None:
        # Borrar en un cofre que nunca pudo guardar nada es un no-op válido.
        return None
