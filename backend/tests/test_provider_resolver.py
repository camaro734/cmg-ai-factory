"""Pruebas del `ProviderResolver`: precedencia panel → entorno → stub.

Ninguna prueba sale a la red. La resolución de "qué credencial se usa" se
comprueba con fábricas espía que registran la clave con la que se construiría el
adaptador, y con un registro y un cofre en memoria: así se ejercita la
precedencia y la pereza (cambiar la clave surte efecto sin reconstruir nada) sin
depender del cifrado real ni de ningún proveedor.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.exceptions import NotImplementedAdapterError
from app.domain.entities.ai_provider import (
    AIProviderId,
    AIProviderSettings,
    default_settings,
)
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import (
    CredentialMetadata,
    CredentialVault,
    CredentialVaultError,
)
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, LLMProviderError, Message
from app.infrastructure.llm.anthropic_provider import AnthropicProvider
from app.infrastructure.llm.gemini_provider import GeminiProvider
from app.infrastructure.llm.kimi_provider import KimiProvider
from app.infrastructure.llm.openai_provider import OpenAIProvider
from app.infrastructure.llm.resolver import (
    ProviderResolver,
    _ProviderWiring,
    build_provider_resolver,
)
from app.infrastructure.llm.stubs import (
    AnthropicProviderStub,
    GeminiProviderStub,
    KimiProviderStub,
    OpenAIProviderStub,
)

#: Respaldo por entorno usado en las pruebas de precedencia.
ENTORNO = SecretStr("clave-de-entorno")


# --- Dobles en memoria ------------------------------------------------------


class _FakeRegistry(AIProviderRegistry):
    def __init__(self) -> None:
        self._by_id: dict[AIProviderId, AIProviderSettings] = {}

    def get(self, provider_id: AIProviderId) -> AIProviderSettings | None:
        return self._by_id.get(provider_id)

    def list_all(self) -> tuple[AIProviderSettings, ...]:
        return tuple(self._by_id.values())

    def save(self, settings: AIProviderSettings) -> None:
        self._by_id[settings.provider_id] = settings

    def set_enabled(self, provider_id: AIProviderId, *, enabled: bool) -> None:
        base = default_settings(provider_id, now=datetime.now(UTC), actor="test")
        self._by_id[provider_id] = replace(base, enabled=enabled, has_credential=enabled)


class _FakeVault(CredentialVault):
    def __init__(self, *, unreadable: bool = False) -> None:
        self._secrets: dict[AIProviderId, str] = {}
        self._unreadable = unreadable

    def store(self, provider_id: AIProviderId, secret: str, *, now: datetime) -> None:
        self._secrets[provider_id] = secret

    def read(self, provider_id: AIProviderId) -> str | None:
        if self._unreadable:
            raise CredentialVaultError("cofre ilegible")
        return self._secrets.get(provider_id)

    def metadata(self, provider_id: AIProviderId) -> CredentialMetadata:
        return CredentialMetadata(has_credential=provider_id in self._secrets, updated_at=None)

    def delete(self, provider_id: AIProviderId) -> None:
        self._secrets.pop(provider_id, None)


class _RecordingProvider(LLMProvider):
    """Adaptador de mentira que recuerda con qué clave se construyó.

    `complete` devuelve la clave como contenido, para poder comprobar —a través
    del proxy perezoso— qué credencial se usó en cada llamada."""

    name = "recording"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        return CompletionResult(content=self.api_key, model=model, input_tokens=0, output_tokens=0)


def _resolver(
    *,
    registry: _FakeRegistry,
    vault: _FakeVault,
    env_credential: SecretStr | None,
) -> ProviderResolver:
    """Resolver con un único proveedor ("openai") de fábrica espía."""
    wirings = {
        "openai": _ProviderWiring(
            provider_id=AIProviderId.OPENAI,
            factory=lambda key: _RecordingProvider(key),
            env_credential=env_credential,
            stub_factory=OpenAIProviderStub,
        ),
    }
    return ProviderResolver(wirings, registry=registry, vault=vault)


# --- Precedencia ------------------------------------------------------------


def test_el_panel_gana_al_entorno_cuando_esta_activo() -> None:
    registry = _FakeRegistry()
    vault = _FakeVault()
    vault.store(AIProviderId.OPENAI, "clave-del-panel", now=datetime.now(UTC))
    registry.set_enabled(AIProviderId.OPENAI, enabled=True)

    resolver = _resolver(registry=registry, vault=vault, env_credential=ENTORNO)

    active = resolver.active_provider("openai")
    assert isinstance(active, _RecordingProvider)
    assert active.api_key == "clave-del-panel"


def test_sin_panel_cae_al_entorno() -> None:
    registry = _FakeRegistry()
    vault = _FakeVault()  # sin credencial guardada

    resolver = _resolver(registry=registry, vault=vault, env_credential=ENTORNO)

    active = resolver.active_provider("openai")
    assert isinstance(active, _RecordingProvider)
    assert active.api_key == "clave-de-entorno"


def test_sin_panel_ni_entorno_cae_al_stub() -> None:
    resolver = _resolver(registry=_FakeRegistry(), vault=_FakeVault(), env_credential=None)

    assert isinstance(resolver.active_provider("openai"), OpenAIProviderStub)


def test_credencial_guardada_pero_proveedor_inactivo_no_gana_al_entorno() -> None:
    # "dado de alta pero NO activo": el panel no aporta credencial, se cae al
    # respaldo de entorno (o al stub si no lo hubiera).
    registry = _FakeRegistry()
    vault = _FakeVault()
    vault.store(AIProviderId.OPENAI, "clave-del-panel", now=datetime.now(UTC))
    registry.set_enabled(AIProviderId.OPENAI, enabled=False)

    resolver = _resolver(registry=registry, vault=vault, env_credential=ENTORNO)

    assert resolver.active_provider("openai").api_key == "clave-de-entorno"  # type: ignore[attr-defined]


def test_un_cofre_ilegible_no_rompe_y_cae_al_respaldo() -> None:
    registry = _FakeRegistry()
    vault = _FakeVault(unreadable=True)
    vault.store(AIProviderId.OPENAI, "clave-del-panel", now=datetime.now(UTC))
    registry.set_enabled(AIProviderId.OPENAI, enabled=True)

    resolver = _resolver(registry=registry, vault=vault, env_credential=ENTORNO)

    # No propaga la excepción del cofre: la trata como "sin credencial del panel".
    assert resolver.active_provider("openai").api_key == "clave-de-entorno"  # type: ignore[attr-defined]


# --- Pereza: cambios sin reiniciar ------------------------------------------


async def test_cambiar_la_clave_del_panel_surte_efecto_sin_reconstruir() -> None:
    registry = _FakeRegistry()
    vault = _FakeVault()
    resolver = _resolver(registry=registry, vault=vault, env_credential=ENTORNO)

    # El proxy se obtiene UNA vez; luego cambia el estado del panel.
    proxy = resolver.resolve("openai")

    primero = await proxy.complete([Message(role="user", content="hola")], model="m")
    assert primero.content == "clave-de-entorno"  # aún no hay panel

    vault.store(AIProviderId.OPENAI, "clave-nueva-del-panel", now=datetime.now(UTC))
    registry.set_enabled(AIProviderId.OPENAI, enabled=True)

    segundo = await proxy.complete([Message(role="user", content="hola")], model="m")
    assert segundo.content == "clave-nueva-del-panel"  # el mismo proxy ya la usa


async def test_desactivar_desde_el_panel_degrada_en_la_siguiente_llamada() -> None:
    registry = _FakeRegistry()
    vault = _FakeVault()
    vault.store(AIProviderId.OPENAI, "clave-del-panel", now=datetime.now(UTC))
    registry.set_enabled(AIProviderId.OPENAI, enabled=True)
    resolver = _resolver(registry=registry, vault=vault, env_credential=ENTORNO)

    proxy = resolver.resolve("openai")
    assert (await proxy.complete([Message(role="user", content="h")], model="m")).content == (
        "clave-del-panel"
    )

    # Desactivar el proveedor degrada al respaldo de entorno, sin reiniciar.
    registry.set_enabled(AIProviderId.OPENAI, enabled=False)
    assert (await proxy.complete([Message(role="user", content="h")], model="m")).content == (
        "clave-de-entorno"
    )


# --- Nombre desconocido y cableado real -------------------------------------


def test_un_proveedor_desconocido_lanza_un_error_claro() -> None:
    resolver = _resolver(registry=_FakeRegistry(), vault=_FakeVault(), env_credential=None)

    with pytest.raises(LLMProviderError) as exc:
        resolver.resolve("gemini")

    assert "gemini" in str(exc.value)
    assert "openai" in str(exc.value)


def _settings(**overrides: object) -> Settings:
    return Settings(
        api_keys=[{"principal_id": "test", "role": "admin", "key": "k" * 40}],  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )


def test_build_provider_resolver_cablea_los_cuatro_proveedores() -> None:
    # Sin panel ni entorno: los cuatro caen a su stub correspondiente.
    resolver = build_provider_resolver(_settings(), registry=_FakeRegistry(), vault=_FakeVault())
    assert isinstance(resolver.active_provider("openai"), OpenAIProviderStub)
    assert isinstance(resolver.active_provider("anthropic"), AnthropicProviderStub)
    assert isinstance(resolver.active_provider("gemini"), GeminiProviderStub)
    assert isinstance(resolver.active_provider("kimi"), KimiProviderStub)


def test_build_provider_resolver_usa_el_entorno_como_respaldo() -> None:
    resolver = build_provider_resolver(
        _settings(  # type: ignore[arg-type]
            openai_api_key="sk-oai",
            anthropic_api_key="sk-ant",
            gemini_api_key="AIza-gem",
            kimi_api_key="sk-kimi",
        ),
        registry=_FakeRegistry(),
        vault=_FakeVault(),
    )
    assert isinstance(resolver.active_provider("openai"), OpenAIProvider)
    assert isinstance(resolver.active_provider("anthropic"), AnthropicProvider)
    assert isinstance(resolver.active_provider("gemini"), GeminiProvider)
    assert isinstance(resolver.active_provider("kimi"), KimiProvider)


async def test_el_stub_falla_ruidosamente_al_usarse() -> None:
    resolver = build_provider_resolver(_settings(), registry=_FakeRegistry(), vault=_FakeVault())
    with pytest.raises(NotImplementedAdapterError):
        await resolver.resolve("anthropic").complete(
            [Message(role="user", content="Hola.")], model="claude-x"
        )
