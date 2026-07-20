"""Comandos de Proveedores de IA (administración).

Cuatro actos distintos, cuatro clases: guardar configuración no es lo mismo
que guardar una credencial, ni que borrarla, ni que probar la conexión. Cada
uno se audita por separado y ninguno registra el valor de una credencial (ver
`domain/ports/ai_provider_audit_log.py`).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

from app.core.exceptions import ConflictError
from app.domain.entities.ai_provider import (
    AIProviderId,
    AIProviderSettings,
    ProviderConnectionTestResult,
    default_settings,
)
from app.domain.ports.ai_provider_audit_log import (
    AIProviderAuditAction,
    AIProviderAuditEntry,
    AIProviderAuditLog,
)
from app.domain.ports.ai_provider_connection_tester import ProviderConnectionTester
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import CredentialVault, CredentialVaultError
from app.domain.services import ai_provider_rules

NO_CREDENTIAL_MESSAGE = (
    "Este proveedor no tiene una credencial configurada: no hay nada que probar."
)

# Espera entre reintentos de la prueba de conexión. Corta a propósito: es una
# comprobación interactiva desde la interfaz de administración.
RETRY_BACKOFF_SECONDS = 0.5


def _current(
    registry: AIProviderRegistry, vault: CredentialVault, provider_id: AIProviderId
) -> AIProviderSettings:
    stored = registry.get(provider_id) or default_settings(
        provider_id, now=datetime.now(UTC), actor="system"
    )
    return ai_provider_rules.apply_credential_metadata(stored, vault.metadata(provider_id))


class UpdateAIProviderSettings:
    def __init__(
        self,
        registry: AIProviderRegistry,
        vault: CredentialVault,
        audit_log: AIProviderAuditLog,
    ) -> None:
        self._registry = registry
        self._vault = vault
        self._audit_log = audit_log

    def execute(
        self,
        provider_id: AIProviderId,
        *,
        enabled: bool,
        display_name: str,
        base_url: str | None,
        default_model: str | None,
        default_voice_id: str | None,
        default_voice_model: str | None,
        timeout_seconds: int,
        max_retries: int,
        actor: str,
    ) -> AIProviderSettings:
        now = datetime.now(UTC)
        current = _current(self._registry, self._vault, provider_id)

        updated = ai_provider_rules.apply_settings_update(
            current,
            enabled=enabled,
            display_name=display_name,
            base_url=base_url,
            default_model=default_model,
            default_voice_id=default_voice_id,
            default_voice_model=default_voice_model,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            now=now,
            actor=actor,
        )
        self._registry.save(updated)
        self._audit_log.record(
            AIProviderAuditEntry(
                occurred_at=now,
                actor=actor,
                provider_id=provider_id,
                action=AIProviderAuditAction.SETTINGS_UPDATED,
                outcome="enabled" if updated.enabled else "disabled",
            )
        )
        return updated


class SetAIProviderCredential:
    def __init__(
        self,
        registry: AIProviderRegistry,
        vault: CredentialVault,
        audit_log: AIProviderAuditLog,
    ) -> None:
        self._registry = registry
        self._vault = vault
        self._audit_log = audit_log

    def execute(self, provider_id: AIProviderId, *, secret: str, actor: str) -> AIProviderSettings:
        now = datetime.now(UTC)
        was_configured = self._vault.metadata(provider_id).has_credential

        try:
            self._vault.store(provider_id, secret, now=now)
        except CredentialVaultError as exc:
            raise ConflictError(str(exc)) from exc

        current = _current(self._registry, self._vault, provider_id)
        self._registry.save(current)

        self._audit_log.record(
            AIProviderAuditEntry(
                occurred_at=now,
                actor=actor,
                provider_id=provider_id,
                action=(
                    AIProviderAuditAction.CREDENTIAL_ROTATED
                    if was_configured
                    else AIProviderAuditAction.CREDENTIAL_STORED
                ),
                outcome="stored",
            )
        )
        return current


class RemoveAIProviderCredential:
    def __init__(
        self,
        registry: AIProviderRegistry,
        vault: CredentialVault,
        audit_log: AIProviderAuditLog,
    ) -> None:
        self._registry = registry
        self._vault = vault
        self._audit_log = audit_log

    def execute(self, provider_id: AIProviderId, *, actor: str) -> AIProviderSettings:
        now = datetime.now(UTC)
        self._vault.delete(provider_id)

        current = _current(self._registry, self._vault, provider_id)
        self._registry.save(current)

        self._audit_log.record(
            AIProviderAuditEntry(
                occurred_at=now,
                actor=actor,
                provider_id=provider_id,
                action=AIProviderAuditAction.CREDENTIAL_REMOVED,
                outcome="removed",
            )
        )
        return current


class TestAIProviderConnection:
    """Prueba la conexión con la credencial guardada. NUNCA acepta una
    credencial en la petición: siempre usa la que ya está en el cofre, para que
    no exista una vía por la que un secreto viaje en el cuerpo de esta llamada."""

    def __init__(
        self,
        registry: AIProviderRegistry,
        vault: CredentialVault,
        tester: ProviderConnectionTester,
        audit_log: AIProviderAuditLog,
    ) -> None:
        self._registry = registry
        self._vault = vault
        self._tester = tester
        self._audit_log = audit_log

    async def execute(self, provider_id: AIProviderId, *, actor: str) -> AIProviderSettings:
        now = datetime.now(UTC)
        current = _current(self._registry, self._vault, provider_id)

        if not current.has_credential:
            raise ConflictError(NO_CREDENTIAL_MESSAGE)

        try:
            credential = self._vault.read(provider_id)
        except CredentialVaultError as exc:
            raise ConflictError(str(exc)) from exc

        if credential is None:
            raise ConflictError(NO_CREDENTIAL_MESSAGE)

        outcome = None
        attempts = current.max_retries + 1
        for attempt in range(attempts):
            outcome = await self._tester.test(
                provider_id,
                credential=credential,
                base_url=current.base_url,
                model=current.default_model,
                timeout_seconds=current.timeout_seconds,
            )
            if outcome.success or attempt == attempts - 1:
                break
            await asyncio.sleep(RETRY_BACKOFF_SECONDS)

        assert outcome is not None  # el bucle corre al menos una vez (attempts >= 1)

        tested_at = datetime.now(UTC)
        updated = replace(
            current,
            last_test=ProviderConnectionTestResult(
                tested_at=tested_at,
                tested_by=actor,
                success=outcome.success,
                detail=outcome.detail,
            ),
        )
        self._registry.save(updated)

        self._audit_log.record(
            AIProviderAuditEntry(
                occurred_at=now,
                actor=actor,
                provider_id=provider_id,
                action=AIProviderAuditAction.CONNECTION_TESTED,
                outcome="success" if outcome.success else "failure",
            )
        )
        return updated
