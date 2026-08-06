"""Adaptador de búsqueda web sobre la API de Brave Search (ADR 0020).

Sin SDK de terceros: una única petición GET HTTPS con la librería estándar,
igual que los adaptadores de LLM. Se eligió Brave frente a alternativas tipo
Tavily porque su API es un GET simple con cabecera de autenticación — encaja
con el probador de conexión genérico del panel (`http_profiles`) sin
excepciones — y su plan gratuito basta para el volumen de la fábrica.

### Sobre la credencial

La clave nunca se registra, ni aparece en un error, ni en el `repr`. La aporta
el **resolver perezoso** (`LazyResolvedWebSearch`): en cada búsqueda se vuelve a
leer del cofre del panel (`CredentialVault`, `provider_id=brave_search`), así
que dar de alta o rotar la clave surte efecto sin reiniciar, exactamente como
con los proveedores de LLM. Sin credencial se lanza
`WebSearchUnavailableError`, y el Investigador degrada a trabajar sin web.

Los resultados son CONTENIDO EXTERNO NO CONFIABLE: aquí solo se garantiza la
forma (título, URL http(s), extracto acotado); el saneado fino y la
delimitación son de `research_safety`, en el dominio.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.exceptions import DomainValidationError
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import CredentialVault, CredentialVaultError
from app.domain.ports.web_search import (
    WebSearch,
    WebSearchError,
    WebSearchResult,
    WebSearchUnavailableError,
)

logger = get_logger(__name__)

API_URL = "https://api.search.brave.com/res/v1/web/search"

#: Timeout propio de una búsqueda (AFA_RESEARCH_SEARCH_TIMEOUT_SECONDS): una
#: búsqueda no es una generación, y esperar más que esto no aporta.
DEFAULT_TIMEOUT_SECONDS = 15

#: Techo duro de resultados por consulta, pida lo que pida quien llama.
MAX_RESULTS_CAP = 10

NO_CREDENTIAL_MESSAGE = "No hay credencial de Brave Search configurada en el panel de Proveedores."
START_FAILURE_MESSAGE = "No se ha podido hablar con la API de Brave Search."
UNEXPECTED_RESPONSE_MESSAGE = "La API de Brave Search no ha devuelto una respuesta reconocible."


class BraveSearchAdapter(WebSearch):
    """Adaptador real. `api_key` llega en claro solo el tiempo de la petición."""

    name = "brave_search"

    def __init__(self, *, api_key: str, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def __repr__(self) -> str:  # pragma: no cover - defensa adicional
        return "BraveSearchAdapter(api_key='<redactado>')"

    async def search(self, query: str, *, max_results: int = 5) -> tuple[WebSearchResult, ...]:
        limite = max(1, min(max_results, MAX_RESULTS_CAP))
        url = f"{API_URL}?{urllib.parse.urlencode({'q': query, 'count': limite})}"
        peticion = urllib.request.Request(  # noqa: S310 - URL fija https + query codificada
            url,
            method="GET",
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": self._api_key,
            },
        )
        try:
            cuerpo = await asyncio.to_thread(self._fetch, peticion)
        except urllib.error.HTTPError as exc:
            logger.warning("brave_search_http_error", status=exc.code)
            raise WebSearchError(f"Brave Search respondió HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            logger.warning("brave_search_inalcanzable", error=type(exc).__name__)
            raise WebSearchError(START_FAILURE_MESSAGE) from exc

        return self._parse(cuerpo, limite)

    def _fetch(self, peticion: urllib.request.Request) -> bytes:
        with urllib.request.urlopen(  # noqa: S310 - misma URL ya construida
            peticion, timeout=self._timeout_seconds
        ) as respuesta:
            return respuesta.read()  # type: ignore[no-any-return]

    @staticmethod
    def _parse(cuerpo: bytes, limite: int) -> tuple[WebSearchResult, ...]:
        try:
            datos: Any = json.loads(cuerpo.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebSearchError(UNEXPECTED_RESPONSE_MESSAGE) from exc

        brutos = datos.get("web", {}).get("results") if isinstance(datos, dict) else None
        if not isinstance(brutos, list):
            raise WebSearchError(UNEXPECTED_RESPONSE_MESSAGE)

        resultados: list[WebSearchResult] = []
        for item in brutos[:limite]:
            if not isinstance(item, dict):
                continue
            try:
                resultados.append(
                    WebSearchResult(
                        title=str(item.get("title", "")),
                        url=str(item.get("url", "")),
                        snippet=str(item.get("description", "")),
                    )
                )
            except DomainValidationError:
                # Un resultado sin URL http(s) no es utilizable: se descarta.
                continue
        return tuple(resultados)


class LazyResolvedWebSearch(WebSearch):
    """Proxy que re-resuelve la credencial del cofre en cada búsqueda.

    Es lo que se cablea en la aplicación: guardarlo no congela ninguna clave,
    porque cada `search` vuelve a preguntar al registro y al cofre — la misma
    resolución perezosa que `ProviderResolver` hace para los LLM. Sin proveedor
    activo o sin credencial, `WebSearchUnavailableError`: el Investigador
    degrada, no finge.
    """

    name = "brave_search"

    def __init__(
        self,
        *,
        registry: AIProviderRegistry,
        vault: CredentialVault,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._registry = registry
        self._vault = vault
        self._timeout_seconds = timeout_seconds

    async def search(self, query: str, *, max_results: int = 5) -> tuple[WebSearchResult, ...]:
        credencial = self._credential()
        if credencial is None:
            raise WebSearchUnavailableError(NO_CREDENTIAL_MESSAGE)
        adaptador = BraveSearchAdapter(api_key=credencial, timeout_seconds=self._timeout_seconds)
        return await adaptador.search(query, max_results=max_results)

    def _credential(self) -> str | None:
        """Credencial vigente del panel, o `None`. Nunca deja escapar el cofre."""
        entry = self._registry.get(AIProviderId.BRAVE_SEARCH)
        if entry is None or not entry.enabled:
            return None
        if not self._vault.metadata(AIProviderId.BRAVE_SEARCH).has_credential:
            return None
        try:
            secreto = self._vault.read(AIProviderId.BRAVE_SEARCH)
        except CredentialVaultError:
            logger.warning("credencial_de_busqueda_ilegible")
            return None
        return secreto or None
