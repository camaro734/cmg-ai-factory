"""Reglas de negocio de Proveedores de IA.

Las invariantes "de forma" (rangos, campos obligatorios) ya las impone
`AIProviderSettings.__post_init__`; aquí vive la única regla de aplicación:
cómo se combina una configuración existente con los cambios que pide un
administrador, sin dejar nunca que la petición fije campos que no le
corresponden (`has_credential`, `credential_updated_at`, `last_test`,
`updated_at`, `updated_by`).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from app.domain.entities.ai_provider import AIProviderSettings
from app.domain.exceptions import DomainValidationError
from app.domain.ports.credential_vault import CredentialMetadata

CANNOT_ENABLE_WITHOUT_CREDENTIAL = (
    "No se puede activar un proveedor sin una credencial configurada."
)


def apply_settings_update(
    current: AIProviderSettings,
    *,
    enabled: bool,
    display_name: str,
    base_url: str | None,
    default_model: str | None,
    default_voice_id: str | None,
    default_voice_model: str | None,
    timeout_seconds: int,
    max_retries: int,
    now: datetime,
    actor: str,
) -> AIProviderSettings:
    """Construye la configuración resultante. Valida al construirse (frozen
    dataclass): una combinación inválida lanza `DomainValidationError` antes de
    guardarse nada.

    `current.has_credential` debe venir ya refrescado desde `CredentialVault`
    (ver `apply_credential_metadata`): esta función es la única que rechaza
    activar un proveedor sin credencial, precisamente porque solo ella conoce
    la intención del administrador (`enabled`) en el mismo instante que el
    estado real del cofre.
    """
    if enabled and not current.has_credential:
        raise DomainValidationError(CANNOT_ENABLE_WITHOUT_CREDENTIAL)

    return replace(
        current,
        enabled=enabled,
        display_name=display_name,
        base_url=base_url,
        default_model=default_model,
        default_voice_id=default_voice_id,
        default_voice_model=default_voice_model,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        updated_at=now,
        updated_by=actor,
    )


def apply_credential_metadata(
    current: AIProviderSettings, metadata: CredentialMetadata
) -> AIProviderSettings:
    """Refresca `has_credential`/`credential_updated_at` desde la única fuente de
    verdad (`CredentialVault`), sin tocar el resto de la configuración.

    Si al refrescar resulta que ya no hay credencial y el proveedor seguía
    activo, se desactiva: un proveedor activo sin credencial es un estado que
    `AIProviderSettings` ya rechaza en su invariante.
    """
    enabled = current.enabled and metadata.has_credential
    return replace(
        current,
        enabled=enabled,
        has_credential=metadata.has_credential,
        credential_updated_at=metadata.updated_at,
        credential_hint=metadata.hint,
    )
