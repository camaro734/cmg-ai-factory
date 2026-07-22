"""Resolución de proveedores de LLM por nombre, con credencial desde el panel.

Dado un nombre ("anthropic", "openai", "gemini", "kimi"), el resolver decide
qué adaptador atiende una llamada. La credencial se resuelve con esta
**precedencia**:

1. **Almacén cifrado del panel** (`CredentialVault`), si el proveedor está dado
   de alta y **activo** en el registro (`AIProviderRegistry`) y tiene una
   credencial guardada. Es la vía normal de gestión: se administra desde la UI
   sin tocar `.env`.
2. **Variable de entorno** (`AFA_OPENAI_API_KEY` / `AFA_ANTHROPIC_API_KEY` /
   `AFA_GEMINI_API_KEY` / `AFA_KIMI_API_KEY`) como **respaldo/bootstrap**, si
   el panel no aporta credencial.
3. **Stub ruidoso** si no hay ninguna de las dos: no finge una respuesta, lanza
   `NotImplementedAdapterError` al usarse.

## Perezoso a propósito

`resolve(name)` no devuelve un adaptador ya construido, sino un **proxy** que
vuelve a resolver la credencial **en cada `complete()`**. Así, dar de alta,
rotar, activar o desactivar una clave desde el panel surte efecto en la
siguiente llamada, **sin reiniciar el backend**. Ese proxy es lo que se cablea
en `app.state.llm_provider`: quien lo tenga guardado no se queda con una clave
vieja.

## Sobre la credencial

La credencial en claro solo existe dentro de `active_provider`, el tiempo justo
de construir el adaptador con ella. Nunca se registra ni viaja en una excepción:
un cofre ilegible se trata como "sin credencial del panel" y se cae al respaldo,
igual que haría el propio `CredentialVault`.

Pedir un proveedor **desconocido** (un nombre que no está en el catálogo) es
un error de programación y se rechaza de inmediato con `LLMProviderError`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import SecretStr

from app.core.config import Settings
from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import CredentialVault, CredentialVaultError
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, LLMProviderError, Message
from app.infrastructure.llm.anthropic_provider import AnthropicProvider
from app.infrastructure.llm.gemini_provider import GeminiProvider
from app.infrastructure.llm.kimi_provider import KimiProvider
from app.infrastructure.llm.openai_provider import OpenAIProvider
from app.infrastructure.llm.stubs import (
    AnthropicProviderStub,
    GeminiProviderStub,
    KimiProviderStub,
    OpenAIProviderStub,
)

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _ProviderWiring:
    """Cómo se construye un proveedor y de dónde salen sus credenciales.

    `provider_id` enlaza el nombre del resolver con la entrada del panel; `None`
    cuando el proveedor no se gestiona desde el panel. `factory` construye el
    adaptador real a partir de una clave; `None` cuando no hay integración real.
    `env_credential` es el respaldo por entorno. `stub_factory` es el último
    recurso, que falla ruidosamente.
    """

    provider_id: AIProviderId | None
    factory: Callable[[str], LLMProvider] | None
    env_credential: SecretStr | None
    stub_factory: Callable[[], LLMProvider]


class _LazyResolvedProvider(LLMProvider):
    """Proxy que re-resuelve el adaptador activo en cada `complete()`.

    Es lo que devuelve `resolve`: guardar esta instancia (por ejemplo en
    `app.state.llm_provider`) no congela ninguna credencial, porque cada llamada
    vuelve a preguntar al resolver cuál es la clave vigente.
    """

    def __init__(self, name: str, resolver: ProviderResolver) -> None:
        self.name = name
        self._resolver = resolver

    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult:
        provider = self._resolver.active_provider(self.name)
        return await provider.complete(messages, model=model, max_tokens=max_tokens)


class ProviderResolver:
    """Resuelve proveedores de LLM por nombre con la precedencia del módulo."""

    def __init__(
        self,
        wirings: dict[str, _ProviderWiring],
        *,
        registry: AIProviderRegistry,
        vault: CredentialVault,
    ) -> None:
        self._wirings = wirings
        self._registry = registry
        self._vault = vault

    def resolve(self, name: str) -> LLMProvider:
        """Devuelve un proxy perezoso para el proveedor `name`.

        No resuelve la credencial ahora: lo hace en cada `complete()` (ver
        `active_provider`). Un nombre desconocido lanza `LLMProviderError`.
        """
        self._require_known(name)
        return _LazyResolvedProvider(name, self)

    def active_provider(self, name: str) -> LLMProvider:
        """Adaptador que atendería una llamada **ahora mismo**, según la
        precedencia panel → entorno → stub. Se recalcula en cada invocación."""
        wiring = self._require_known(name)

        panel_credential = self._panel_credential(wiring)
        if panel_credential is not None and wiring.factory is not None:
            return wiring.factory(panel_credential)

        if wiring.factory is not None and wiring.env_credential is not None:
            return wiring.factory(wiring.env_credential.get_secret_value())

        return wiring.stub_factory()

    # --- Interno ------------------------------------------------------------

    def _require_known(self, name: str) -> _ProviderWiring:
        try:
            return self._wirings[name]
        except KeyError:
            conocidos = ", ".join(sorted(self._wirings))
            raise LLMProviderError(
                f"Proveedor de LLM desconocido: '{name}'. Conocidos: {conocidos}."
            ) from None

    def _panel_credential(self, wiring: _ProviderWiring) -> str | None:
        """Credencial del panel si el proveedor está dado de alta y activo.

        Devuelve `None` —y el resolver cae al respaldo— si el proveedor no se
        gestiona desde el panel, no está activo, no tiene credencial guardada, o
        el cofre no puede leerla. Nunca deja escapar la excepción del cofre.
        """
        if wiring.provider_id is None or wiring.factory is None:
            return None

        entry = self._registry.get(wiring.provider_id)
        if entry is None or not entry.enabled:
            return None

        if not self._vault.metadata(wiring.provider_id).has_credential:
            return None

        try:
            secret = self._vault.read(wiring.provider_id)
        except CredentialVaultError:
            logger.warning("credencial_de_panel_ilegible", provider_id=wiring.provider_id.value)
            return None

        return secret or None


def build_provider_resolver(
    settings: Settings,
    *,
    registry: AIProviderRegistry,
    vault: CredentialVault,
) -> ProviderResolver:
    """Construye el resolver con el cableado real de los cuatro proveedores.

    El respaldo por entorno sale de `settings` (enmascarado como `SecretStr`);
    la vía normal es el panel, a través de `registry` + `vault`.
    """
    wirings: dict[str, _ProviderWiring] = {
        "openai": _ProviderWiring(
            provider_id=AIProviderId.OPENAI,
            factory=lambda key: OpenAIProvider(api_key=key),
            env_credential=settings.openai_api_key,
            stub_factory=OpenAIProviderStub,
        ),
        "anthropic": _ProviderWiring(
            provider_id=AIProviderId.ANTHROPIC,
            factory=lambda key: AnthropicProvider(api_key=key),
            env_credential=settings.anthropic_api_key,
            stub_factory=AnthropicProviderStub,
        ),
        "gemini": _ProviderWiring(
            provider_id=AIProviderId.GOOGLE_GEMINI,
            factory=lambda key: GeminiProvider(api_key=key),
            env_credential=settings.gemini_api_key,
            stub_factory=GeminiProviderStub,
        ),
        "kimi": _ProviderWiring(
            provider_id=AIProviderId.MOONSHOT_KIMI,
            factory=lambda key: KimiProvider(api_key=key),
            env_credential=settings.kimi_api_key,
            stub_factory=KimiProviderStub,
        ),
    }
    return ProviderResolver(wirings, registry=registry, vault=vault)
