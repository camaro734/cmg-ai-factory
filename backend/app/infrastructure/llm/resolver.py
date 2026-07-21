"""Resolución de proveedores de LLM por nombre.

Sustituye al cableado único `app.state.llm_provider` de un solo proveedor: dado
un nombre ("anthropic", "openai", "kimi"), el resolver devuelve el adaptador
correspondiente —el real si su credencial está configurada, o el stub si no—.

Un stub cubre siempre a un proveedor no configurado: no finge una respuesta,
lanza `NotImplementedAdapterError` al usarse (falla ruidosamente). Así, pedir
"anthropic" sin `AFA_ANTHROPIC_API_KEY` no rompe el arranque, pero cualquier
intento de completar con él falla con un mensaje claro en lugar de en silencio.

Pedir un proveedor **desconocido** (un nombre que no es ninguno de los tres) es
distinto: es un error de programación, y se rechaza de inmediato con
`LLMProviderError`, sin llegar a construir ni invocar nada.
"""

from __future__ import annotations

from app.core.config import Settings
from app.domain.ports.llm_provider import LLMProvider, LLMProviderError
from app.infrastructure.llm.anthropic_provider import AnthropicProvider
from app.infrastructure.llm.openai_provider import OpenAIProvider
from app.infrastructure.llm.stubs import (
    AnthropicProviderStub,
    KimiProviderStub,
    OpenAIProviderStub,
)


class ProviderResolver:
    """Mapa inmutable de nombre de proveedor a su adaptador (real o stub)."""

    def __init__(self, providers: dict[str, LLMProvider]) -> None:
        self._providers = providers

    def resolve(self, name: str) -> LLMProvider:
        """Devuelve el adaptador del proveedor `name`.

        Un proveedor conocido pero sin credencial devuelve su stub (que falla
        ruidosamente al usarse). Un nombre desconocido lanza `LLMProviderError`.
        """
        try:
            return self._providers[name]
        except KeyError:
            conocidos = ", ".join(sorted(self._providers))
            raise LLMProviderError(
                f"Proveedor de LLM desconocido: '{name}'. Conocidos: {conocidos}."
            ) from None


def build_provider_resolver(settings: Settings) -> ProviderResolver:
    """Construye el resolver a partir de la configuración validada al arrancar.

    Cada proveedor arranca real solo si su credencial está declarada; si no, su
    stub. Kimi es siempre stub: todavía no tiene integración real. Ninguna
    credencial se lee del entorno de este proceso: llega ya validada en
    `settings`, enmascarada como `SecretStr`.
    """
    if settings.anthropic_api_key is not None:
        anthropic_provider: LLMProvider = AnthropicProvider(
            api_key=settings.anthropic_api_key.get_secret_value()
        )
    else:
        anthropic_provider = AnthropicProviderStub()

    if settings.openai_api_key is not None:
        openai_provider: LLMProvider = OpenAIProvider(
            api_key=settings.openai_api_key.get_secret_value()
        )
    else:
        openai_provider = OpenAIProviderStub()

    return ProviderResolver(
        {
            "anthropic": anthropic_provider,
            "openai": openai_provider,
            "kimi": KimiProviderStub(),
        }
    )
