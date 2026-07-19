"""Salida segura de un comando: redacción y recorte. Función pura.

Sin E/S, sin subprocesos, sin reloj. Todo lo que decide qué sale de la fábrica
hacia un cliente HTTP vive aquí, para poder probarlo exhaustivamente sin lanzar
un solo proceso.

El orden importa y es **acotar → redactar → recortar**:

1. El adaptador acota lo que lee del proceso (32 KiB por extremo de cada flujo):
   sin ese tope, un `build` verboso podría agotar la memoria del backend.
2. Aquí se **redacta** lo acotado.
3. Y solo después se **recorta** a lo que se guarda (8 KiB por flujo).

Redactar antes de recortar no es un detalle de estilo: si se recortara primero,
un corte podría partir un secreto por la mitad y dejar la primera mitad visible,
que es exactamente lo que no queremos.

Lo que se conserva a propósito: las rutas **relativas**. Son justo la parte útil
de la salida de pytest, ruff o tsc, y no revelan nada de la máquina.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.domain.entities.command_run import (
    FORBIDDEN_PATH_PREFIXES,
    MAX_STREAM_BYTES,
    CommandOutput,
)

#: Espacio reservado para la marca de recorte, para que el resultado nunca
#: supere el límite por añadirla.
TRUNCATION_MARKER_BUDGET = 64

REDACTED = "<redactado>"
REDACTED_PATH = "<ruta>"

# Cualquier ruta absoluta que quede tras sustituir las conocidas. Los prefijos
# son los mismos que `CommandOutput` rechaza, para que redacción e invariante no
# puedan discrepar.
_PATH_ROOTS = "|".join(prefijo.strip("/") for prefijo in FORBIDDEN_PATH_PREFIXES)
ABSOLUTE_PATH = re.compile(rf"/(?:{_PATH_ROOTS})(?:/[^\s'\"`,;:)\]]*)*")

#: Patrones de secreto. Se sustituye **el valor**, no la línea entera: saber que
#: había un token es información útil; su contenido no.
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # clave: valor / CLAVE=valor, con el nombre delatando qué es
    re.compile(
        r"(?i)\b([A-Za-z0-9_\-]*(?:api[_\-]?key|token|password|passwd|secret|credential)"
        r"[A-Za-z0-9_\-]*)(\s*[:=]\s*)(\S+)"
    ),
    # Authorization: Bearer xxx — el esquema (`Bearer`, `Basic`...) se consume
    # con el valor: si no, el patrón redactaría la palabra `Bearer` y dejaría
    # intacto justo el token que viene detrás.
    re.compile(r"(?i)\b(authorization)(\s*[:=]\s*)(?:\w+\s+)?(\S+)"),
    re.compile(r"(?i)\b(bearer)(\s+)(\S+)"),
)

#: Formas reconocibles de credencial, que no necesitan una etiqueta al lado.
SECRET_TOKENS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]+"),
)

PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)


def redact(text: str, known_paths: Sequence[tuple[str, str]] = ()) -> str:
    """Sustituye secretos y rutas absolutas por marcadores estables.

    `known_paths` son pares `(ruta literal, marcador)` —la del workspace, la del
    repositorio, la raíz de la fábrica—. Se aplican de la más larga a la más
    corta para que una ruta contenida en otra no rompa la sustitución de la
    mayor: si `/opt/f` se sustituyera antes que `/opt/f/w`, la segunda ya no
    existiría.
    """
    if not text:
        return text

    resultado = PRIVATE_KEY_BLOCK.sub(REDACTED, text)

    for patron in SECRET_PATTERNS:
        resultado = patron.sub(rf"\1\2{REDACTED}", resultado)

    for patron in SECRET_TOKENS:
        resultado = patron.sub(REDACTED, resultado)

    for ruta, marcador in sorted(known_paths, key=lambda par: len(par[0]), reverse=True):
        if ruta:
            resultado = resultado.replace(ruta, marcador)

    return ABSOLUTE_PATH.sub(REDACTED_PATH, resultado)


def truncate_head_and_tail(text: str, limit_bytes: int = MAX_STREAM_BYTES) -> tuple[str, bool]:
    """Recorta a `limit_bytes` conservando principio **y** final.

    La cola importa tanto como la cabeza: el error de un `pytest` o de un `build`
    suele estar en las últimas líneas, y un recorte que solo guardara el
    principio dejaría fuera justo lo que se quiere leer.

    Se recorta sobre bytes, no sobre caracteres, porque el límite es de bytes;
    `errors="ignore"` descarta el carácter multibyte que el corte pueda partir.
    """
    datos = text.encode("utf-8")
    if len(datos) <= limit_bytes:
        return text, False

    presupuesto = max(limit_bytes - TRUNCATION_MARKER_BUDGET, 0)
    mitad = presupuesto // 2

    cabeza = datos[:mitad].decode("utf-8", errors="ignore")
    cola = datos[len(datos) - mitad :].decode("utf-8", errors="ignore") if mitad else ""
    omitidos = len(datos) - 2 * mitad

    return f"{cabeza}\n[... {omitidos} bytes omitidos ...]\n{cola}", True


def safe_output(
    stdout: str,
    stderr: str,
    known_paths: Sequence[tuple[str, str]] = (),
) -> CommandOutput:
    """Convierte la salida cruda de un proceso en algo apto para guardar y devolver.

    Es el **único** camino por el que la salida de un comando llega a un
    registro o a una respuesta HTTP, y por tanto el único sitio donde hay que
    mirar para saber qué puede escaparse.
    """
    stdout_limpio, stdout_recortado = truncate_head_and_tail(redact(stdout, known_paths))
    stderr_limpio, stderr_recortado = truncate_head_and_tail(redact(stderr, known_paths))

    return CommandOutput(
        stdout=stdout_limpio,
        stderr=stderr_limpio,
        stdout_truncated=stdout_recortado,
        stderr_truncated=stderr_recortado,
    )
