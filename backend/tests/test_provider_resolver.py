"""Pruebas del `ProviderResolver` y su construcción desde la configuración.

Ninguna prueba sale a la red: construir un adaptador real (`AnthropicProvider`,
`OpenAIProvider`) no toca la red —solo instancia su cliente—, y los stubs no
tienen cliente. Se comprueba la resolución por nombre: proveedor real cuando su
clave está declarada, stub que falla ruidosamente cuando no, y error claro ante
un nombre desconocido.
"""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.exceptions import NotImplementedAdapterError
from app.domain.ports.llm_provider import LLMProviderError, Message
from app.infrastructure.llm.anthropic_provider import AnthropicProvider
from app.infrastructure.llm.openai_provider import OpenAIProvider
from app.infrastructure.llm.resolver import ProviderResolver, build_provider_resolver
from app.infrastructure.llm.stubs import (
    AnthropicProviderStub,
    KimiProviderStub,
    OpenAIProviderStub,
)


def _settings(**overrides: object) -> Settings:
    """Ajustes válidos salvo por lo que el test quiera cambiar."""
    return Settings(
        api_keys=[{"principal_id": "test", "role": "admin", "key": "k" * 40}],  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )


def test_con_clave_anthropic_el_resolver_devuelve_el_proveedor_real() -> None:
    resolver = build_provider_resolver(_settings(anthropic_api_key="sk-ant-xxx"))  # type: ignore[arg-type]

    assert isinstance(resolver.resolve("anthropic"), AnthropicProvider)


def test_con_clave_openai_el_resolver_devuelve_el_proveedor_real() -> None:
    resolver = build_provider_resolver(_settings(openai_api_key="sk-oai-xxx"))  # type: ignore[arg-type]

    assert isinstance(resolver.resolve("openai"), OpenAIProvider)


def test_sin_claves_el_resolver_devuelve_los_stubs() -> None:
    resolver = build_provider_resolver(_settings())

    assert isinstance(resolver.resolve("anthropic"), AnthropicProviderStub)
    assert isinstance(resolver.resolve("openai"), OpenAIProviderStub)
    # Kimi es siempre stub: no se implementa.
    assert isinstance(resolver.resolve("kimi"), KimiProviderStub)


async def test_el_stub_de_anthropic_sin_clave_falla_ruidosamente() -> None:
    resolver = build_provider_resolver(_settings())
    proveedor = resolver.resolve("anthropic")

    # No finge una respuesta: lanza al usarse, en lugar de fallar en silencio.
    with pytest.raises(NotImplementedAdapterError):
        await proveedor.complete([Message(role="user", content="Hola.")], model="claude-x")


def test_un_proveedor_desconocido_lanza_un_error_claro() -> None:
    resolver = build_provider_resolver(_settings())

    with pytest.raises(LLMProviderError) as exc:
        resolver.resolve("gemini")

    # El error nombra el proveedor pedido y enumera los conocidos.
    assert "gemini" in str(exc.value)
    assert "anthropic" in str(exc.value)


def test_resolver_directo_sobre_un_mapa_conocido() -> None:
    # El resolver es un mapa inmutable; su unidad no depende de la configuración.
    stub = KimiProviderStub()
    resolver = ProviderResolver({"kimi": stub})

    assert resolver.resolve("kimi") is stub
    with pytest.raises(LLMProviderError):
        resolver.resolve("openai")
