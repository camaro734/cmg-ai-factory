"""Validación del HTML de un mockup del Diseñador. Función pura, fail-closed.

Sin E/S, sin subprocesos, sin reloj. Un mockup (ADR 0019) es un único documento
HTML autocontenido —CSS inline, sin JS ni dependencias externas—. Este módulo lo
**valida**, no lo limpia: si contiene cualquier construcción prohibida, lo
rechaza entero con `MockupValidationError`. No intenta "arreglar" HTML hostil,
porque limpiar es un juego que se pierde; rechazar es un juego que se gana.

Es **defensa en profundidad**. La barrera real es el `<iframe sandbox>` sin
`allow-scripts` con que el frontend lo renderiza (ADR 0019): aunque un script se
colara, no se ejecutaría. Esta validación existe para que un mockup con script no
llegue siquiera a persistirse, y para que un modelo que ignore las instrucciones
del prompt produzca un error tipado, no un artefacto peligroso.

Qué se rechaza:

- `<script>` y otras etiquetas que cargan o ejecutan (`<iframe>`, `<object>`,
  `<embed>`, `<link>`, `<base>`, `<meta http-equiv>`),
- manejadores de eventos en línea (`onclick=`, `onload=`... cualquier `on*=`),
- URIs ejecutables (`javascript:`, `vbscript:`) y `data:` capaz de script
  (`data:text/html`, `data:image/svg`, `data:application/...`),
- cualquier **recurso externo que se descargue de la red**: una URL de red
  (`http:`, `https:`, `ftp:`, `ws:`/`wss:`) o protocol-relative (`//host`) en un
  atributo que **carga** un recurso (`src`, `srcset`, `poster`, `background`,
  `action`, `formaction`) o en un `url(...)`/`@import` de CSS.

Qué NO se rechaza, a propósito, porque **no descarga nada**: una URL que aparece
como identificador o destino de navegación —`xmlns="http://www.w3.org/2000/svg"`
de un `<svg>` en línea, el namespace de `<html>`, un `<a href="https://…">`
(cuya navegación el sandbox ya bloquea), un comentario o el texto—. Una versión
anterior rechazaba cualquier `http://` en cualquier posición, y eso convertía un
SVG en línea —técnica autocontenida y legítima— en un falso "recurso externo":
un mockup perfectamente seguro no debe caer por declarar un namespace XML.
"""

from __future__ import annotations

import re

from app.domain.exceptions import DomainValidationError

#: Tope de tamaño del HTML de un mockup. Un documento autocontenido con CSS inline
#: cabe de sobra; el tope acota lo que se persiste y lo que viaja por la API.
MAX_MOCKUP_HTML_CHARS = 200_000


class MockupValidationError(DomainValidationError):
    """El HTML de un mockup contiene una construcción prohibida (ADR 0019)."""


#: `data:` de imagen ráster: la única forma de `data:` que se admite. Un mockup
#: puede necesitar un placeholder incrustado, pero nunca `data:text/html` ni
#: `data:image/svg` (que pueden llevar script) ni `data:application/...`.
_ALLOWED_DATA_URI = re.compile(r"data:image/(?:png|jpe?g|gif|webp)[;,]", re.IGNORECASE)

#: Patrones prohibidos, cada uno con el motivo que se muestra al rechazar. El
#: orden no importa: basta con que uno dispare para rechazar el mockup entero.
_FORBIDDEN: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"<\s*script\b", re.IGNORECASE), "contiene una etiqueta <script>"),
    (re.compile(r"<\s*/?\s*iframe\b", re.IGNORECASE), "contiene una etiqueta <iframe>"),
    (re.compile(r"<\s*object\b", re.IGNORECASE), "contiene una etiqueta <object>"),
    (re.compile(r"<\s*embed\b", re.IGNORECASE), "contiene una etiqueta <embed>"),
    (re.compile(r"<\s*applet\b", re.IGNORECASE), "contiene una etiqueta <applet>"),
    (
        re.compile(r"<\s*link\b", re.IGNORECASE),
        "carga una hoja de estilos o recurso externo con <link>",
    ),
    (re.compile(r"<\s*base\b", re.IGNORECASE), "contiene una etiqueta <base>"),
    (
        re.compile(r"<\s*meta\b[^>]*http-equiv", re.IGNORECASE),
        "contiene un <meta http-equiv> (redirección o política)",
    ),
    # Manejador de evento en línea: un atributo `on*=`. Debe empezar como
    # atributo (tras un espacio, comilla o barra) para no confundir con texto.
    (
        re.compile(r"""[\s"'/]on[a-z]+\s*=""", re.IGNORECASE),
        "contiene un manejador de eventos en línea (on*=)",
    ),
    (re.compile(r"javascript\s*:", re.IGNORECASE), "contiene una URI javascript:"),
    (re.compile(r"vbscript\s*:", re.IGNORECASE), "contiene una URI vbscript:"),
    (re.compile(r"@import\b", re.IGNORECASE), "usa @import de CSS (recurso externo)"),
)

#: Una URL de RED: un esquema que descarga (`http:`, `https:`, `ftp:`, `ws:`/
#: `wss:`) o una referencia protocol-relative (`//host`). Solo cuenta como recurso
#: externo cuando aparece en un contexto que DE VERDAD carga algo (ver abajo): una
#: URL de red en un `xmlns`, un `<a href>` o el texto no descarga nada.
_NET = r"(?:(?:https?|ftp|wss?)\s*:|//)"

#: Atributos que cargan un recurso de la red. **No** incluye `href` (la navegación
#: de un `<a>` la bloquea el sandbox) ni `xmlns` (un namespace no se descarga); sí
#: `data`/`action`/`formaction` (envío de formulario) y los de medios. `<object
#: data=…>`, `<iframe src=…>`, `<link href=…>` ya se rechazan como etiqueta antes.
_FETCHING_ATTR_URL = re.compile(
    rf"""\b(?:src|srcset|poster|background|action|formaction)\s*=\s*["']?\s*{_NET}""",
    re.IGNORECASE,
)

#: `url(...)` de CSS apuntando a la red (background-image, @font-face src, …). Un
#: `url(#id)` (referencia local, p. ej. un gradiente SVG) o un `url(data:…)` no
#: entran aquí: no son red.
_CSS_URL_NET = re.compile(rf"""url\(\s*["']?\s*{_NET}""", re.IGNORECASE)


def _has_forbidden_data_uri(html: str) -> bool:
    """True si hay algún `data:` que no sea una imagen ráster permitida."""
    for match in re.finditer(r"data\s*:", html, re.IGNORECASE):
        fragmento = html[match.start() : match.start() + 32]
        if not _ALLOWED_DATA_URI.match(fragmento.replace(" ", "")):
            return True
    return False


def validate_mockup_html(html: str) -> str:
    """Devuelve el HTML si es un mockup válido; si no, lanza `MockupValidationError`.

    Es el único camino por el que un mockup se acepta como artefacto: quien lo
    reciba puede persistirlo y renderizarlo sabiendo que ya pasó por aquí.
    """
    if not html.strip():
        raise MockupValidationError("El mockup no puede estar vacío.")

    if len(html) > MAX_MOCKUP_HTML_CHARS:
        raise MockupValidationError(
            f"El mockup supera el máximo de {MAX_MOCKUP_HTML_CHARS} caracteres."
        )

    for patron, motivo in _FORBIDDEN:
        if patron.search(html):
            raise MockupValidationError(f"El mockup {motivo}.")

    if _FETCHING_ATTR_URL.search(html) or _CSS_URL_NET.search(html):
        raise MockupValidationError(
            "El mockup carga un recurso externo por red (un atributo de recurso o un "
            "url() de CSS apunta a la red)."
        )

    if _has_forbidden_data_uri(html):
        raise MockupValidationError(
            "El mockup usa una URI data: capaz de ejecutar código o cargar contenido."
        )

    return html
