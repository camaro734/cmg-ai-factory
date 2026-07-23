"""Puerto de búsqueda web, de solo lectura (ADR 0020).

La única capacidad nueva que el rol Investigador añade a la fábrica: buscar en
la web y recibir resultados **como datos**. El puerto no descarga páginas, no
sigue enlaces y no escribe nada: devuelve título, URL y extracto de cada
resultado, y quien los consuma debe sanearlos (`research_safety`) antes de
acercarlos a un prompt.

Los adaptadores viven en `app/infrastructure/search/`. La credencial se toma
del cofre del panel por `provider_id`, igual que la de los proveedores de LLM
(resolución perezosa: rotar la clave surte efecto sin reiniciar). Sin
credencial, el adaptador lanza `WebSearchUnavailableError` y el Investigador
degrada a trabajar solo con conocimiento del modelo, declarándolo en su informe.

Este puerto es **nuevo**: no toca ninguno de los puertos existentes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.domain.exceptions import AIFactoryError, DomainValidationError


class WebSearchError(AIFactoryError):
    """La búsqueda no ha podido completarse (red, proveedor, respuesta ilegible).

    El mensaje nunca incluye la credencial ni el cuerpo crudo de la respuesta.
    """


class WebSearchUnavailableError(WebSearchError):
    """No hay credencial de búsqueda configurada: la capacidad no está operativa.

    No es un fallo transitorio: quien la captura degrada a trabajar sin web, no
    reintenta.
    """


@dataclass(frozen=True, slots=True)
class WebSearchResult:
    """Un resultado de búsqueda, tal cual lo devuelve el proveedor.

    Es contenido EXTERNO NO CONFIABLE: el adaptador solo garantiza la forma
    (título, URL http(s), extracto); el saneado del texto es responsabilidad de
    quien lo consuma (`research_safety`), antes de acercarlo a un prompt.
    """

    title: str
    url: str
    snippet: str

    def __post_init__(self) -> None:
        if not self.url.startswith(("http://", "https://")):
            raise DomainValidationError("Un resultado de búsqueda necesita una URL http(s).")


class WebSearch(ABC):
    """Contrato mínimo de un buscador web de solo lectura."""

    name: str

    @abstractmethod
    async def search(self, query: str, *, max_results: int = 5) -> tuple[WebSearchResult, ...]:
        """Resultados para `query`, como datos. Lanza `WebSearchError` si falla
        y `WebSearchUnavailableError` si no hay credencial configurada."""
