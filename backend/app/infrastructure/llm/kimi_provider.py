"""Proveedor de Kimi (Moonshot AI) real, vía el endpoint internacional.

La API de https://api.moonshot.ai/v1 es compatible con el formato Chat
Completions de OpenAI: mismo esquema de petición y respuesta. Se implementa
sin SDK de terceros, igual que `OpenAIProvider`, cambiando únicamente la URL
base y añadiendo la credencial como `Bearer` en la cabecera `Authorization`.

### Sobre la credencial

La clave nunca se registra, ni aparece en un mensaje de error, ni en el
`repr` de esta instancia. Se recibe ya en claro desde `app/main.py` —que la
lee de `Settings.kimi_api_key`, un `SecretStr`— y solo se usa para construir
la cabecera `Authorization`. Los errores de red (`URLError`) pueden llevar en
su `repr` la URL o la cabecera; por eso **nunca se propagan tal cual**: se
traduce el tipo a un mensaje fijo y neutro.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

from app.core.logging import get_logger
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, LLMProviderError, Message

logger = get_logger(__name__)

API_URL = "https://api.moonshot.ai/v1/chat/completions"
REQUEST_TIMEOUT_SECONDS = 60

START_FAILURE_MESSAGE = "No se ha podido hablar con la API de Kimi (Moonshot AI)."
UNEXPECTED_RESPONSE_MESSAGE = "La API de Kimi no ha devuelto una respuesta reconocible."


class KimiProvider(LLMProvider):
    """Adaptador real. `api_key` sale de la configuración validada al arrancar,
    nunca del entorno de este proceso ni de la petición de un cliente."""

    name = "kimi"

    def __init__(self, *, api_key: str, timeout_seconds: int = REQUEST_TIMEOUT_SECONDS) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def __repr__(self) -> str:  # pragma: no cover - defensa adicional
        return "KimiProvider(api_key='<redactado>')"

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
                "max_tokens": max_tokens,
                "messages": [
                    {"role": mensaje.role, "content": mensaje.content} for mensaje in messages
                ],
            }
        ).encode("utf-8")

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
        except urllib.error.URLError as exc:
            # El repr de URLError puede incluir el cuerpo de la respuesta o
            # cabeceras: no se propaga, solo se registra el nombre de la clase.
            logger.warning("kimi_llamada_fallida", error=type(exc).__name__)
            raise LLMProviderError(START_FAILURE_MESSAGE) from None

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
