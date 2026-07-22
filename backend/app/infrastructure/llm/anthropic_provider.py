"""Proveedor de Anthropic (Claude) real, vía el SDK oficial `anthropic`.

A diferencia de `OpenAIProvider` —que habla JSON por HTTPS con la librería
estándar— aquí sí se usa el SDK oficial: es la vía soportada por Anthropic para
el conteo de tokens y el mapeo de roles, y evita reimplementar su protocolo a
mano.

El puerto `LLMProvider.complete` es asíncrono, pero el SDK expone un cliente
**síncrono** (`anthropic.Anthropic`). Se respeta el contrato existente lanzando
la llamada bloqueante en un hilo aparte con `asyncio.to_thread`, igual que
`OpenAIProvider` con `urllib` o `GitHubCliProvider` con `subprocess.run`: así no
se bloquea el bucle de eventos y no se introduce un cliente asíncrono nuevo.

### Sobre la credencial

**La clave nunca se registra, ni aparece en un mensaje de error, ni en el
`repr` de esta instancia.** Se recibe ya en claro desde `app/main.py` —que la
lee de `Settings.anthropic_api_key`, un `SecretStr` que la propia configuración
enmascara— y solo se usa para construir el cliente del SDK. Los errores del SDK
pueden llevar en su `repr` el cuerpo crudo de la respuesta de Anthropic (que
podría contener el texto revisado) o cabeceras; por eso **nunca se propagan tal
cual**: se traduce el tipo a un mensaje fijo y neutro y se registra solo el
nombre de la clase de la excepción.
"""

from __future__ import annotations

import asyncio
import math
from typing import Literal

import anthropic
from anthropic.types import Message as AnthropicMessage
from anthropic.types import MessageParam, TextBlock

from app.core.logging import get_logger
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, LLMProviderError, Message

logger = get_logger(__name__)

REQUEST_TIMEOUT_SECONDS = 60

#: A partir de este tope de salida el timeout deja de ser fijo y crece con el
#: tamaño pedido: una respuesta grande —el mockup del Diseñador (ADR 0019), miles
#: de tokens de HTML— tarda más que un JSON corto del CTO, y un timeout fijo de 60
#: s la cortaba a media generación (APITimeoutError). Por debajo de este tope, el
#: timeout es el base (una petición pequeña no gana margen que no necesita).
_BASELINE_MAX_TOKENS = 4096

#: Ritmo de generación (tokens/s) con el que se DIMENSIONA el timeout. Deliberadamente
#: conservador (el real es más alto): así el margen sobra y no se corta una
#: generación legítima. No mide nada; solo acota cuánto esperar.
_GEN_TOKENS_PER_SECOND = 40


def request_timeout_seconds(max_tokens: int, *, base: int = REQUEST_TIMEOUT_SECONDS) -> float:
    """Timeout para una petición de `max_tokens`. Función pura.

    El base para peticiones pequeñas (≤ `_BASELINE_MAX_TOKENS`); por encima, suma
    tiempo proporcional a los tokens extra. Así el CTO (JSON corto) mantiene su
    timeout de siempre y el Diseñador (HTML grande) obtiene el que necesita, sin
    inflar el de nadie más ni tocar el resolver.
    """
    extra = max(0, max_tokens - _BASELINE_MAX_TOKENS)
    return base + math.ceil(extra / _GEN_TOKENS_PER_SECOND)


START_FAILURE_MESSAGE = "No se ha podido hablar con la API de Anthropic."
UNEXPECTED_RESPONSE_MESSAGE = "La API de Anthropic no ha devuelto una respuesta reconocible."

#: Rol del puerto que Anthropic no recibe como mensaje: viaja en el parámetro
#: `system` de la API, no en la lista de mensajes (ver `_split_messages`).
_SYSTEM_ROLE = "system"


class AnthropicProvider(LLMProvider):
    """Adaptador real. `api_key` sale de la configuración validada al arrancar,
    nunca del entorno de este proceso ni de la petición de un cliente."""

    name = "anthropic"

    def __init__(self, *, api_key: str, timeout_seconds: int = REQUEST_TIMEOUT_SECONDS) -> None:
        # El cliente guarda la clave; esta clase no conserva una copia aparte.
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout_seconds)
        # Base para dimensionar el timeout por petición según `max_tokens`.
        self._base_timeout = timeout_seconds

    def __repr__(self) -> str:  # pragma: no cover - defensa adicional
        return "AnthropicProvider(api_key='<redactado>')"

    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult:
        system, conversation = _split_messages(messages)

        # La llamada de red del SDK es bloqueante; se lanza en un hilo aparte
        # para no bloquear el bucle de eventos.
        mensaje = await asyncio.to_thread(
            self._create,
            model=model,
            max_tokens=max_tokens,
            system=system,
            conversation=conversation,
        )
        return _parse_message(mensaje, model=model)

    # --- Interno ------------------------------------------------------------

    def _create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str | None,
        conversation: list[MessageParam],
    ) -> AnthropicMessage:
        try:
            # `system` es opcional: si no había ningún mensaje "system", se omite
            # (`anthropic.omit`) en lugar de mandar una cadena vacía. El timeout se
            # ajusta al tamaño pedido: una respuesta grande necesita más que 60 s.
            cliente = self._client.with_options(
                timeout=request_timeout_seconds(max_tokens, base=self._base_timeout)
            )
            return cliente.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system if system is not None else anthropic.omit,
                messages=conversation,
            )
        except anthropic.AnthropicError as exc:
            # El `repr` de la excepción del SDK puede incluir el cuerpo crudo de
            # la respuesta o cabeceras (potencialmente la clave). No se propaga:
            # solo se registra el nombre de la clase.
            logger.warning("anthropic_llamada_fallida", error=type(exc).__name__)
            raise LLMProviderError(START_FAILURE_MESSAGE) from None


def _split_messages(messages: list[Message]) -> tuple[str | None, list[MessageParam]]:
    """Separa los mensajes "system" del resto.

    La API de Anthropic no acepta el rol "system" dentro de la lista de mensajes:
    el contenido de sistema viaja en el parámetro `system` de la petición. Aquí
    se extraen todos los mensajes "system" (unidos por líneas en blanco, por si
    hubiera varios) y se dejan los demás —"user"/"assistant"— tal cual.
    """
    system_parts = [m.content for m in messages if m.role == _SYSTEM_ROLE]
    conversation: list[MessageParam] = [
        {"role": _as_role(m.role), "content": m.content} for m in messages if m.role != _SYSTEM_ROLE
    ]
    system = "\n\n".join(system_parts) if system_parts else None
    return system, conversation


def _as_role(role: str) -> Literal["user", "assistant"]:
    """Rol admitido por la lista de mensajes de Anthropic ("user"/"assistant").

    Cualquier otro rol se rechaza aquí, antes de la llamada de red, con un
    mensaje claro: es un error de programación de quien construye el prompt, no
    un fallo del proveedor, y dejarlo llegar a la API solo cambiaría un error
    claro por uno crudo de Anthropic.
    """
    if role in ("user", "assistant"):
        return role  # type: ignore[return-value]
    raise LLMProviderError(f"Rol de mensaje no admitido por Anthropic: '{role}'.")


def _parse_message(mensaje: AnthropicMessage, *, model: str) -> CompletionResult:
    texto = "".join(bloque.text for bloque in mensaje.content if isinstance(bloque, TextBlock))
    if not texto:
        raise LLMProviderError(UNEXPECTED_RESPONSE_MESSAGE)

    return CompletionResult(
        content=texto,
        model=mensaje.model or model,
        input_tokens=mensaje.usage.input_tokens,
        output_tokens=mensaje.usage.output_tokens,
    )
