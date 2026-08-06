"""STUBS de proveedores de LLM: el fallback ruidoso cuando no hay credencial.

Los adaptadores reales existen (`openai_provider.py`, `anthropic_provider.py`,
`gemini_provider.py`, `kimi_provider.py`); el `ProviderResolver` monta estos
stubs solo cuando un proveedor no tiene credencial ni en el panel ni en el
entorno. Ninguna de estas clases realiza llamadas de red ni lee credenciales:
cada método lanza NotImplementedAdapterError a propósito, para que un proveedor
sin configurar falle de forma ruidosa en lugar de fingir que funciona.
"""

from __future__ import annotations

from app.core.exceptions import NotImplementedAdapterError
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, Message


class _UnimplementedProvider(LLMProvider):
    name = "unimplemented"

    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult:
        raise NotImplementedAdapterError(
            f"El adaptador '{self.name}' es un stub: todavía no hay integración real."
        )


class OpenAIProviderStub(_UnimplementedProvider):
    """Fallback sin credencial; el adaptador real es `openai_provider.py`."""

    name = "openai"


class AnthropicProviderStub(_UnimplementedProvider):
    """Fallback sin credencial; el adaptador real es `anthropic_provider.py`."""

    name = "anthropic"


class GeminiProviderStub(_UnimplementedProvider):
    """Stub de Google Gemini. La integración real está en GeminiProvider."""

    name = "gemini"


class KimiProviderStub(_UnimplementedProvider):
    """Stub de Moonshot/Kimi. La integración real está en KimiProvider."""

    name = "kimi"
