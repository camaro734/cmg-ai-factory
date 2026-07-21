"""Ciclo completo de una credencial gestionada desde el panel.

Ejercita los casos de uso reales (registro JSON, cofre cifrado y auditoría, todo
en `tmp_path`) para "anthropic": alta de la clave, activación, prueba de
conexión, rotación y desactivación. Comprueba que cada paso queda auditado, que
la pista (últimos 4 caracteres) acompaña a la credencial, y que el
`ProviderResolver` usa la clave del panel en cuanto el proveedor está activo y
la suelta al desactivarlo — todo sin tocar el entorno ni reiniciar nada.
"""

from __future__ import annotations

import secrets
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import SecretStr

from app.application.use_cases.ai_provider_commands import (
    RemoveAIProviderCredential,
    SetAIProviderCredential,
    UpdateAIProviderSettings,
)
from app.application.use_cases.ai_provider_commands import (
    TestAIProviderConnection as ConnectionTestUseCase,  # renombrado: pytest no debe recolectarlo
)
from app.application.use_cases.ai_provider_queries import GetAIProvider
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_audit_log import AIProviderAuditAction
from app.domain.ports.ai_provider_connection_tester import (
    ConnectionTestOutcome,
    ProviderConnectionTester,
)
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, Message
from app.infrastructure.llm.resolver import ProviderResolver, _ProviderWiring
from app.infrastructure.llm.stubs import AnthropicProviderStub
from app.infrastructure.state.encrypted_file_credential_vault import EncryptedFileCredentialVault
from app.infrastructure.state.json_ai_provider_audit_log import JsonAIProviderAuditLog
from app.infrastructure.state.json_ai_provider_registry import JsonAIProviderRegistry

PROVIDER = AIProviderId.ANTHROPIC
ACTOR = "admin-de-prueba"
CLAVE = "sk-ant-api03-CLAVE-larga-de-prueba-ABCD"
CLAVE_ROTADA = "sk-ant-api03-otra-clave-distinta-WXYZ"


class _RecordingTester(ProviderConnectionTester):
    """Prueba de conexión de mentira: recuerda la credencial que recibió."""

    def __init__(self, *, success: bool = True) -> None:
        self.received_credential: str | None = None
        self._success = success

    async def test(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        model: str | None,
        timeout_seconds: int,
    ) -> ConnectionTestOutcome:
        self.received_credential = credential
        return ConnectionTestOutcome(success=self._success, detail="ok simulado")


class _RecordingProvider(LLMProvider):
    name = "recording"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        return CompletionResult(content="", model=model, input_tokens=0, output_tokens=0)


@pytest.fixture
def vault(tmp_path: Path) -> EncryptedFileCredentialVault:
    return EncryptedFileCredentialVault(
        tmp_path / "credentials", master_key=secrets.token_bytes(32)
    )


@pytest.fixture
def registry(tmp_path: Path) -> JsonAIProviderRegistry:
    return JsonAIProviderRegistry(tmp_path / "providers")


@pytest.fixture
def audit(tmp_path: Path) -> JsonAIProviderAuditLog:
    return JsonAIProviderAuditLog(tmp_path / "audit")


def _resolver_con_credencial_espia(
    registry: JsonAIProviderRegistry, vault: EncryptedFileCredentialVault
) -> tuple[ProviderResolver, list[str]]:
    """Resolver real (registro + cofre) con fábrica espía para 'anthropic'."""
    claves_usadas: list[str] = []

    def factory(key: str) -> LLMProvider:
        claves_usadas.append(key)
        return _RecordingProvider(key)

    wirings = {
        "anthropic": _ProviderWiring(
            provider_id=PROVIDER,
            factory=factory,
            env_credential=SecretStr("clave-de-entorno-respaldo"),
            stub_factory=AnthropicProviderStub,
        ),
    }
    return ProviderResolver(wirings, registry=registry, vault=vault), claves_usadas


def _acciones(audit: JsonAIProviderAuditLog) -> list[AIProviderAuditAction]:
    return [entry.action for entry in audit.list_all(PROVIDER)]


async def test_ciclo_completo_de_credencial_desde_el_panel(
    registry: JsonAIProviderRegistry,
    vault: EncryptedFileCredentialVault,
    audit: JsonAIProviderAuditLog,
) -> None:
    set_credential = SetAIProviderCredential(registry, vault, audit)
    update_settings = UpdateAIProviderSettings(registry, vault, audit)
    tester = _RecordingTester(success=True)
    test_connection = ConnectionTestUseCase(registry, vault, tester, audit)
    remove_credential = RemoveAIProviderCredential(registry, vault, audit)
    get_provider = GetAIProvider(registry, vault)
    resolver, claves_usadas = _resolver_con_credencial_espia(registry, vault)

    # 1. Alta de la clave: queda guardada, con pista de los últimos 4 caracteres.
    tras_alta = set_credential.execute(PROVIDER, secret=CLAVE, actor=ACTOR)
    assert tras_alta.has_credential is True
    assert tras_alta.credential_hint == CLAVE[-4:]
    assert tras_alta.enabled is False  # guardar no activa por sí solo

    # Aún inactivo: el resolver NO usa el panel, cae al respaldo de entorno.
    assert resolver.active_provider("anthropic").api_key == "clave-de-entorno-respaldo"  # type: ignore[attr-defined]

    # 2. Activación explícita.
    tras_activar = update_settings.execute(
        PROVIDER,
        enabled=True,
        display_name=tras_alta.display_name,
        base_url=tras_alta.base_url,
        default_model=tras_alta.default_model,
        default_voice_id=None,
        default_voice_model=None,
        timeout_seconds=tras_alta.timeout_seconds,
        max_retries=tras_alta.max_retries,
        actor=ACTOR,
    )
    assert tras_activar.enabled is True

    # Ahora el resolver usa EXACTAMENTE la clave del panel (descifrada del cofre).
    activo = resolver.active_provider("anthropic")
    assert activo.api_key == CLAVE  # type: ignore[attr-defined]
    assert claves_usadas[-1] == CLAVE

    # 3. Prueba de conexión: usa la credencial guardada, no una del navegador.
    tras_probar = await test_connection.execute(PROVIDER, actor=ACTOR)
    assert tester.received_credential == CLAVE
    assert tras_probar.last_test is not None
    assert tras_probar.last_test.success is True

    # 4. Rotación: nueva clave y nueva pista, sin dejar de estar activo.
    tras_rotar = set_credential.execute(PROVIDER, secret=CLAVE_ROTADA, actor=ACTOR)
    assert tras_rotar.credential_hint == CLAVE_ROTADA[-4:]
    assert resolver.active_provider("anthropic").api_key == CLAVE_ROTADA  # type: ignore[attr-defined]

    # 5. Desactivación por retirada de la credencial: degrada al respaldo.
    tras_retirar = remove_credential.execute(PROVIDER, actor=ACTOR)
    assert tras_retirar.has_credential is False
    assert tras_retirar.enabled is False
    assert tras_retirar.credential_hint is None
    assert resolver.active_provider("anthropic").api_key == "clave-de-entorno-respaldo"  # type: ignore[attr-defined]

    # La consulta de solo lectura ve el mismo estado final.
    assert get_provider.execute(PROVIDER).has_credential is False

    # 6. Todo quedó auditado, en orden.
    assert _acciones(audit) == [
        AIProviderAuditAction.CREDENTIAL_STORED,
        AIProviderAuditAction.SETTINGS_UPDATED,
        AIProviderAuditAction.CONNECTION_TESTED,
        AIProviderAuditAction.CREDENTIAL_ROTATED,
        AIProviderAuditAction.CREDENTIAL_REMOVED,
    ]


async def test_no_se_puede_activar_sin_credencial(
    registry: JsonAIProviderRegistry,
    vault: EncryptedFileCredentialVault,
    audit: JsonAIProviderAuditLog,
) -> None:
    from app.domain.exceptions import DomainValidationError

    update_settings = UpdateAIProviderSettings(registry, vault, audit)

    with pytest.raises(DomainValidationError):
        update_settings.execute(
            PROVIDER,
            enabled=True,
            display_name="Anthropic",
            base_url=None,
            default_model=None,
            default_voice_id=None,
            default_voice_model=None,
            timeout_seconds=30,
            max_retries=2,
            actor=ACTOR,
        )


def test_la_pista_no_permite_reconstruir_la_clave(
    vault: EncryptedFileCredentialVault,
) -> None:
    now = datetime.now().astimezone()
    vault.store(PROVIDER, CLAVE, now=now)

    metadata = vault.metadata(PROVIDER)
    assert metadata.hint == CLAVE[-4:]
    # La pista es solo el final: no contiene el cuerpo de la clave.
    assert CLAVE[:-4] not in (metadata.hint or "")
