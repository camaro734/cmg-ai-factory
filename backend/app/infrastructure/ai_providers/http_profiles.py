"""Perfiles HTTP de "probar conexión", uno por proveedor.

Esta es la pieza que hace modular el añadir un proveedor: `HttpConnectionTester`
(en `http_connection_tester.py`) no conoce ningún proveedor por su nombre,
solo sabe interpretar un `ProviderHttpProfile`. Añadir un proveedor nuevo con
un esquema de autenticación ya cubierto por `AuthStyle` es añadir una entrada
a `HTTP_PROFILES`; ningún caso de uso, endpoint ni regla de permisos cambia.

Nota de alcance (primera fase): el punto de comprobación de cada proveedor es
el más ligero y de solo lectura que documenta públicamente cada API (listar
modelos o voces disponibles). Para AWS Bedrock se asume el modo de
autenticación por "Bedrock API key" (bearer token), no la firma SigV4 con
credenciales IAM de acceso — implementar SigV4 queda fuera de esta primera
fase y no es necesario para lo que se pide (activar/desactivar, guardar,
rotar, probar).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.entities.ai_provider import AIProviderId


class AuthStyle(StrEnum):
    BEARER = "bearer"  # Authorization: Bearer <credencial>
    HEADER_X_API_KEY = "header_x_api_key"  # x-api-key: <credencial> (Anthropic)
    HEADER_XI_API_KEY = "header_xi_api_key"  # xi-api-key: <credencial> (ElevenLabs)
    HEADER_API_KEY = "header_api_key"  # api-key: <credencial> (Azure OpenAI)
    QUERY_KEY = "query_key"  # ?key=<credencial> (Google Gemini)
    OPTIONAL_BEARER = "optional_bearer"  # Bearer si hay credencial; si no, sin cabecera (Ollama)
    HEADER_X_SUBSCRIPTION_TOKEN = "header_x_subscription_token"  # Brave Search


@dataclass(frozen=True, slots=True)
class ProviderHttpProfile:
    auth_style: AuthStyle
    # Ruta relativa a la URL base para la comprobación de solo lectura.
    health_path: str
    extra_headers: dict[str, str] = field(default_factory=dict)


HTTP_PROFILES: dict[AIProviderId, ProviderHttpProfile] = {
    AIProviderId.OPENAI: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.ANTHROPIC: ProviderHttpProfile(
        AuthStyle.HEADER_X_API_KEY,
        "/models",
        extra_headers={"anthropic-version": "2023-06-01"},
    ),
    AIProviderId.GOOGLE_GEMINI: ProviderHttpProfile(AuthStyle.QUERY_KEY, "/models"),
    AIProviderId.ELEVENLABS: ProviderHttpProfile(AuthStyle.HEADER_XI_API_KEY, "/voices"),
    AIProviderId.MOONSHOT_KIMI: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.XAI_GROK: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.MISTRAL: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.DEEPSEEK: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.GROQ: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.OPENROUTER: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.PERPLEXITY: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    AIProviderId.AZURE_OPENAI: ProviderHttpProfile(
        AuthStyle.HEADER_API_KEY, "/openai/models?api-version=2023-05-15"
    ),
    # Ver nota de alcance del módulo: bearer token de Bedrock, no SigV4.
    AIProviderId.AWS_BEDROCK: ProviderHttpProfile(AuthStyle.BEARER, "/foundation-models"),
    AIProviderId.OLLAMA: ProviderHttpProfile(AuthStyle.OPTIONAL_BEARER, "/api/tags"),
    AIProviderId.CUSTOM_OPENAI_COMPATIBLE: ProviderHttpProfile(AuthStyle.BEARER, "/models"),
    # Búsqueda web del Investigador (ADR 0020): una búsqueda mínima de solo
    # lectura es la comprobación más ligera que documenta la API de Brave.
    AIProviderId.BRAVE_SEARCH: ProviderHttpProfile(
        AuthStyle.HEADER_X_SUBSCRIPTION_TOKEN,
        "/web/search?q=ping&count=1",
        extra_headers={"Accept": "application/json"},
    ),
}


def get_http_profile(provider_id: AIProviderId) -> ProviderHttpProfile:
    return HTTP_PROFILES[provider_id]
