"""Proveedor de OpenAI real, vía la API HTTPS de Chat Completions.

Sin SDK de terceros: una única petición HTTPS con la librería estándar, para
no añadir una dependencia nueva a un adaptador que solo habla JSON por HTTPS.

### Sobre la credencial

**La clave nunca se registra, ni aparece en un mensaje de error, ni en el
`repr` de esta instancia.** Se recibe ya en claro desde `app/main.py` —que la
lee de `Settings.openai_api_key`, un `SecretStr` que la propia configuración
enmascara— y solo se usa para construir la cabecera `Authorization` de la
petición saliente. Ningún log de este módulo incluye la clave ni el cuerpo de
una respuesta CON ÉXITO de OpenAI, que podría contener el texto revisado.

El cuerpo de un error HTTP de la API es distinto: es diagnóstico de primera
(modelo inexistente, parámetro no soportado...) y callarlo convierte cualquier
avería en un `HTTPError` mudo imposible de depurar desde fuera. Ese cuerpo sí
viaja en el `LLMProviderError` — acotado y con la clave redactada por si la
API la citara.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

from app.core.logging import get_logger
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, LLMProviderError, Message

logger = get_logger(__name__)

API_URL = "https://api.openai.com/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 60

START_FAILURE_MESSAGE = "No se ha podido hablar con la API de OpenAI."
UNEXPECTED_RESPONSE_MESSAGE = "La API de OpenAI no ha devuelto una respuesta reconocible."
HTTP_ERROR_MESSAGE = "La API de OpenAI respondió HTTP {status}: {detail}"

#: Tope del detalle de un error HTTP que viaja en el `LLMProviderError` y en el
#: log. Suficiente para el mensaje de error de la API; nunca un cuerpo entero.
MAX_ERROR_DETAIL_CHARS = 500


class OpenAIProvider(LLMProvider):
    """Adaptador real. `api_key` sale de la configuración validada al arrancar,
    nunca del entorno de este proceso ni de la petición de un cliente."""

    name = "openai"

    def __init__(self, *, api_key: str, timeout_seconds: int = REQUEST_TIMEOUT_SECONDS) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def __repr__(self) -> str:  # pragma: no cover - defensa adicional
        return "OpenAIProvider(api_key='<redactado>')"

    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult:
        cuerpo_peticion = json.dumps(
            {
                "model": model,
                # `max_tokens` está deprecado en Chat Completions y los modelos
                # de razonamiento (gpt-5.x, o-series) lo rechazan con un 400
                # `unsupported_parameter`; `max_completion_tokens` lo aceptan
                # todos los modelos de chat, también los antiguos (gpt-4*).
                "max_completion_tokens": max_tokens,
                "messages": [
                    {"role": mensaje.role, "content": mensaje.content} for mensaje in messages
                ],
            }
        ).encode("utf-8")

        # La llamada de red es bloqueante (urllib); se lanza en un hilo aparte
        # para no bloquear el bucle de eventos, igual que `GitHubCliProvider`
        # con `subprocess.run`.
        cuerpo_respuesta = await asyncio.to_thread(self._post, cuerpo_peticion)
        return self._parse_response(cuerpo_respuesta, model=model)

    # --- Interno ------------------------------------------------------------

    def _post(self, payload: bytes) -> bytes:
        peticion = urllib.request.Request(  # noqa: S310 - URL fija, sin esquema de usuario
            API_URL,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            },
        )
        try:
            with urllib.request.urlopen(  # noqa: S310 - URL fija, sin esquema de usuario
                peticion, timeout=self._timeout_seconds
            ) as respuesta:
                return bytes(respuesta.read())
        except urllib.error.HTTPError as exc:
            # La API respondió: su cuerpo dice exactamente qué rechazó (modelo
            # inexistente, parámetro no soportado...). Silenciarlo costó dos
            # días de depuración cuando gpt-5.x empezó a rechazar `max_tokens`.
            detalle = self._http_error_detail(exc)
            logger.warning("openai_llamada_fallida", status=exc.code, detalle=detalle)
            raise LLMProviderError(
                HTTP_ERROR_MESSAGE.format(status=exc.code, detail=detalle)
            ) from None
        except urllib.error.URLError as exc:
            # Sin respuesta de la API (DNS, timeout...): el texto de la
            # excepción de urllib puede incluir la URL y su cabecera si algo va
            # muy mal; no se propaga, solo se registra el tipo de error.
            logger.warning("openai_llamada_fallida", error=type(exc).__name__)
            raise LLMProviderError(START_FAILURE_MESSAGE) from None

    def _http_error_detail(self, exc: urllib.error.HTTPError) -> str:
        """El motivo del error de la API: `error.message` si el cuerpo es el JSON
        habitual, el cuerpo crudo si no, y el texto de estado como último recurso.
        Siempre acotado y con la clave redactada."""
        try:
            cuerpo = exc.read().decode("utf-8", errors="replace")
        except (OSError, AttributeError, ValueError):
            cuerpo = ""

        detalle = cuerpo.strip() or str(exc.reason)
        try:
            mensaje = json.loads(cuerpo)["error"]["message"]
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
        else:
            if isinstance(mensaje, str) and mensaje.strip():
                detalle = mensaje.strip()

        return detalle.replace(self._api_key, "<clave redactada>")[:MAX_ERROR_DETAIL_CHARS]

    @staticmethod
    def _parse_response(cuerpo: bytes, *, model: str) -> CompletionResult:
        try:
            datos = json.loads(cuerpo)
            eleccion = datos["choices"][0]["message"]["content"]
            uso = datos.get("usage") or {}
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise LLMProviderError(UNEXPECTED_RESPONSE_MESSAGE) from exc

        return CompletionResult(
            content=str(eleccion),
            model=str(datos.get("model", model)),
            input_tokens=int(uso.get("prompt_tokens", 0)),
            output_tokens=int(uso.get("completion_tokens", 0)),
        )
