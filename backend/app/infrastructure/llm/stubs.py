"""STUBS de proveedores de LLM. NO hay integración real.

Ninguna de estas clases realiza llamadas de red ni lee credenciales. Existen
solo para fijar la forma de los adaptadores futuros (OpenAI, Claude, Kimi).
Cada método lanza NotImplementedAdapterError a propósito: si algo las invoca
por error, falla de forma ruidosa en lugar de fingir que funciona.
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
    """TODO: implementar con el SDK de OpenAI."""

    name = "openai"


class AnthropicProviderStub(_UnimplementedProvider):
    """TODO: implementar con el SDK de Anthropic (Claude)."""

    name = "anthropic"


class GeminiProviderStub(_UnimplementedProvider):
    """Stub de Google Gemini. La integración real está en GeminiProvider."""

    name = "gemini"


class KimiProviderStub(_UnimplementedProvider):
    """Stub de Moonshot/Kimi. La integración real está en KimiProvider."""

    name = "kimi"
