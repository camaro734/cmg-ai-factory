"""Catálogo y configuración de Proveedores de IA (administración).

Esta es la primera fase: solo configuración (activar/desactivar, credencial,
URL base, modelo por defecto, timeout/reintentos, prueba de conexión). No hay
consumo, coste, límites mensuales, asignación por agente ni respaldo
automático todavía — eso son fases posteriores.

## Modularidad

Añadir un proveedor nuevo es añadir una entrada a `AI_PROVIDER_CATALOG` (y, en
infraestructura, su perfil HTTP para la prueba de conexión). Ningún caso de
uso, endpoint ni regla de permisos necesita cambiar: todos operan sobre
`AIProviderId` y `AIProviderDefinition` de forma genérica.

## Sobre la credencial

Ninguna clase de este módulo contiene la credencial en claro. `AIProviderSettings`
solo sabe si hay una credencial guardada (`has_credential`) y cuándo se guardó
por última vez (`credential_updated_at`); el valor vive cifrado en
`CredentialVault` (ver `domain/ports/credential_vault.py`) y nunca cruza hacia
el dominio salvo en el instante de cifrarlo o de probar la conexión.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.exceptions import DomainValidationError

MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 120
MIN_RETRIES = 0
MAX_RETRIES = 5

DEFAULT_TIMEOUT_SECONDS = 30
DEFAULT_RETRIES = 2


class AIProviderId(StrEnum):
    """Los proveedores de esta primera fase. Cerrado a propósito.

    Un proveedor "nuevo" que no esté en esta lista no es un simple ajuste de
    configuración: exige decidir cómo se prueba su conexión, así que entra por
    un cambio de código explícito (una entrada nueva aquí y su perfil HTTP en
    infraestructura), nunca por dato de administración libre.
    """

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE_GEMINI = "google_gemini"
    ELEVENLABS = "elevenlabs"
    MOONSHOT_KIMI = "moonshot_kimi"
    XAI_GROK = "xai_grok"
    MISTRAL = "mistral"
    DEEPSEEK = "deepseek"
    GROQ = "groq"
    OPENROUTER = "openrouter"
    PERPLEXITY = "perplexity"
    AZURE_OPENAI = "azure_openai"
    AWS_BEDROCK = "aws_bedrock"
    OLLAMA = "ollama"
    CUSTOM_OPENAI_COMPATIBLE = "custom_openai_compatible"
    # Búsqueda web del rol Investigador (ADR 0020). No es un proveedor de LLM:
    # su credencial alimenta el puerto de búsqueda (`domain/ports/web_search`).
    BRAVE_SEARCH = "brave_search"


@dataclass(frozen=True, slots=True)
class AIProviderDefinition:
    """Lo que el catálogo sabe de un proveedor, sin nada específico de red.

    Los detalles de cómo se prueba la conexión (cabecera de autenticación, URL
    de comprobación) viven en infraestructura
    (`infrastructure/ai_providers/http_profiles.py`): el dominio solo declara
    qué campos tienen sentido para este proveedor.
    """

    provider_id: AIProviderId
    display_name: str
    default_base_url: str | None
    default_model: str | None
    # True cuando no hay una URL base razonable por defecto (Azure, el
    # proveedor personalizado): sin ella el administrador no puede activar el
    # proveedor. Ollama tiene un valor por defecto local y no lo exige.
    requires_base_url: bool
    # Solo ElevenLabs, hoy. Habilita `default_voice_id`/`default_voice_model`.
    supports_voice_settings: bool


AI_PROVIDER_CATALOG: tuple[AIProviderDefinition, ...] = (
    AIProviderDefinition(
        provider_id=AIProviderId.OPENAI,
        display_name="OpenAI",
        default_base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.ANTHROPIC,
        display_name="Anthropic / Claude",
        default_base_url="https://api.anthropic.com/v1",
        default_model="claude-sonnet-4-5",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.GOOGLE_GEMINI,
        display_name="Google Gemini",
        default_base_url="https://generativelanguage.googleapis.com/v1beta",
        default_model="gemini-2.0-flash",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.ELEVENLABS,
        display_name="ElevenLabs",
        default_base_url="https://api.elevenlabs.io/v1",
        default_model=None,
        requires_base_url=False,
        supports_voice_settings=True,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.MOONSHOT_KIMI,
        display_name="Moonshot AI / Kimi",
        default_base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.XAI_GROK,
        display_name="xAI / Grok",
        default_base_url="https://api.x.ai/v1",
        default_model="grok-2-latest",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.MISTRAL,
        display_name="Mistral",
        default_base_url="https://api.mistral.ai/v1",
        default_model="mistral-large-latest",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.DEEPSEEK,
        display_name="DeepSeek",
        default_base_url="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.GROQ,
        display_name="Groq",
        default_base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.3-70b-versatile",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.OPENROUTER,
        display_name="OpenRouter",
        default_base_url="https://openrouter.ai/api/v1",
        default_model=None,
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.PERPLEXITY,
        display_name="Perplexity",
        default_base_url="https://api.perplexity.ai",
        default_model="sonar",
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.AZURE_OPENAI,
        display_name="Azure OpenAI",
        default_base_url=None,
        default_model=None,
        requires_base_url=True,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.AWS_BEDROCK,
        display_name="AWS Bedrock",
        default_base_url=None,
        default_model=None,
        requires_base_url=True,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.OLLAMA,
        display_name="Ollama",
        default_base_url="http://localhost:11434",
        default_model=None,
        requires_base_url=False,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.CUSTOM_OPENAI_COMPATIBLE,
        display_name="Personalizado (compatible con OpenAI)",
        default_base_url=None,
        default_model=None,
        requires_base_url=True,
        supports_voice_settings=False,
    ),
    AIProviderDefinition(
        provider_id=AIProviderId.BRAVE_SEARCH,
        display_name="Brave Search (búsqueda web)",
        default_base_url="https://api.search.brave.com/res/v1",
        default_model=None,
        requires_base_url=False,
        supports_voice_settings=False,
    ),
)

_CATALOG_BY_ID: dict[AIProviderId, AIProviderDefinition] = {
    definition.provider_id: definition for definition in AI_PROVIDER_CATALOG
}


def get_definition(provider_id: AIProviderId) -> AIProviderDefinition:
    """Único punto de lectura del catálogo. `AIProviderId` ya cierra el dominio,
    así que esto no debería poder fallar salvo que el catálogo quede incompleto."""
    try:
        return _CATALOG_BY_ID[provider_id]
    except KeyError as exc:  # pragma: no cover - defensa, no debería ocurrir
        raise DomainValidationError(
            f"El proveedor '{provider_id.value}' no tiene entrada en el catálogo."
        ) from exc


@dataclass(frozen=True, slots=True)
class ProviderConnectionTestResult:
    """Resultado de la última prueba de conexión. Nunca contiene la credencial
    ni el cuerpo de la respuesta del proveedor: solo un resumen clasificado."""

    tested_at: datetime
    tested_by: str
    success: bool
    detail: str

    def __post_init__(self) -> None:
        if not self.tested_by.strip():
            raise DomainValidationError("El resultado de prueba debe registrar quién la pidió.")
        if not self.detail.strip():
            raise DomainValidationError("El resultado de prueba necesita un detalle.")


@dataclass(frozen=True, slots=True)
class AIProviderSettings:
    """Configuración administrativa de un proveedor. Nunca la credencial.

    `has_credential` y `credential_updated_at` los aporta `CredentialVault`,
    que es la única fuente de verdad sobre si existe una credencial guardada.
    """

    provider_id: AIProviderId
    enabled: bool
    display_name: str
    base_url: str | None
    default_model: str | None
    default_voice_id: str | None
    default_voice_model: str | None
    timeout_seconds: int
    max_retries: int
    has_credential: bool
    credential_updated_at: datetime | None
    last_test: ProviderConnectionTestResult | None
    updated_at: datetime
    updated_by: str
    # Pista NO sensible de la credencial (sus últimos caracteres), aportada por
    # `CredentialVault` igual que `has_credential`. Campo con valor por defecto
    # para no obligar a nombrarlo al reconstruir desde el registro, que nunca lo
    # conoce: lo refresca `apply_credential_metadata`.
    credential_hint: str | None = None

    def __post_init__(self) -> None:
        definition = get_definition(self.provider_id)

        if not self.display_name.strip():
            raise DomainValidationError("El proveedor necesita un nombre visible.")

        if not (MIN_TIMEOUT_SECONDS <= self.timeout_seconds <= MAX_TIMEOUT_SECONDS):
            raise DomainValidationError(
                f"El timeout debe estar entre {MIN_TIMEOUT_SECONDS} y "
                f"{MAX_TIMEOUT_SECONDS} segundos."
            )

        if not (MIN_RETRIES <= self.max_retries <= MAX_RETRIES):
            raise DomainValidationError(
                f"Los reintentos deben estar entre {MIN_RETRIES} y {MAX_RETRIES}."
            )

        if definition.requires_base_url and self.enabled and not (self.base_url or "").strip():
            raise DomainValidationError(
                f"'{definition.display_name}' necesita una URL base para poder activarse."
            )

        if self.base_url is not None:
            scheme = self.base_url.split("://", 1)[0].lower() if "://" in self.base_url else ""
            if scheme not in {"http", "https"}:
                raise DomainValidationError("La URL base debe empezar por http:// o https://.")

        if not definition.supports_voice_settings and (
            self.default_voice_id is not None or self.default_voice_model is not None
        ):
            raise DomainValidationError(
                f"'{definition.display_name}' no admite identificador ni modelo de voz."
            )

        # "Activado sin credencial" NO se rechaza aquí a propósito: esta
        # entidad se reconstruye desde el registro de configuración, que nunca
        # sabe si hay credencial (eso lo sabe solo `CredentialVault`). La regla
        # "no se puede activar sin credencial" la impone
        # `ai_provider_rules.apply_settings_update` al escribir, y
        # `apply_credential_metadata` corrige el estado leído si la credencial
        # se borró después de activar el proveedor.

    @property
    def is_configured(self) -> bool:
        """True si tiene lo mínimo para poder activarse: credencial y, si la
        exige, URL base. No implica que `enabled` sea verdadero."""
        definition = get_definition(self.provider_id)
        if not self.has_credential:
            return False
        return not (definition.requires_base_url and not (self.base_url or "").strip())


def default_settings(provider_id: AIProviderId, *, now: datetime, actor: str) -> AIProviderSettings:
    """Configuración inicial de un proveedor que nunca se ha guardado: desactivado,
    sin credencial y con los valores por defecto del catálogo."""
    definition = get_definition(provider_id)
    return AIProviderSettings(
        provider_id=provider_id,
        enabled=False,
        display_name=definition.display_name,
        base_url=definition.default_base_url,
        default_model=definition.default_model,
        default_voice_id=None,
        default_voice_model=None,
        timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
        max_retries=DEFAULT_RETRIES,
        has_credential=False,
        credential_updated_at=None,
        last_test=None,
        updated_at=now,
        updated_by=actor,
    )
