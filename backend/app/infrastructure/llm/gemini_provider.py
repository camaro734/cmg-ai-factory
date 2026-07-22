"""Proveedor de Google Gemini real, vía la API Generative Language (HTTPS).

Sin SDK de terceros: una única petición HTTPS con la librería estándar, para
no añadir dependencias nuevas. La clave se pasa en el parámetro de query
string `key`, tal y como exige la API pública de Gemini v1beta. Los mensajes
de error no filtran la clave —que viaja en la URL— ni el cuerpo de la
respuesta.

### Mapeo de roles

La API de Gemini no admite el rol "system" en la lista de contenidos: viaja
en el campo `system_instruction.parts` de la petición. El rol "assistant"
se traduce a "model" (la denominación propia de Gemini). El rol "user" se
mantiene igual.

### Sobre la credencial

La clave nunca aparece en un mensaje de error ni en el `repr` de esta
instancia. Se recibe ya en claro desde `app/main.py` —que la lee de
`Settings.gemini_api_key`, un `SecretStr`— y solo se usa para construir la
URL de la petición. Los errores de red (`URLError`) pueden contener la URL
con la clave en el query string: por eso **nunca se propagan tal cual**; se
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

API_BASE_URL = "https://generativelanguage.googleapis.com"
REQUEST_TIMEOUT_SECONDS = 60

START_FAILURE_MESSAGE = "No se ha podido hablar con la API de Google Gemini."
UNEXPECTED_RESPONSE_MESSAGE = "La API de Google Gemini no ha devuelto una respuesta reconocible."

_SYSTEM_ROLE = "system"
_ASSISTANT_ROLE = "assistant"
_GEMINI_MODEL_ROLE = "model"


class GeminiProvider(LLMProvider):
    """Adaptador real. `api_key` sale de la configuración validada al arrancar,
    nunca del entorno de este proceso ni de la petición de un cliente."""

    name = "gemini"

    def __init__(self, *, api_key: str, timeout_seconds: int = REQUEST_TIMEOUT_SECONDS) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    def __repr__(self) -> str:  # pragma: no cover - defensa adicional
        return "GeminiProvider(api_key='<redactado>')"

    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult:
        body = _build_body(messages, max_tokens=max_tokens)
        # La clave va en el query string, no en una cabecera: es el esquema de
        # autenticación de la API pública de Google. La URL no se registra.
        url = f"{API_BASE_URL}/v1beta/models/{model}:generateContent?key={self._api_key}"
        payload = json.dumps(body).encode("utf-8")

        cuerpo_respuesta = await asyncio.to_thread(self._post, url, payload)
        return _parse_response(cuerpo_respuesta, model=model)

    # --- Interno ------------------------------------------------------------

    def _post(self, url: str, payload: bytes) -> bytes:
        peticion = urllib.request.Request(  # noqa: S310 - URL construida internamente
            url,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(  # noqa: S310 - URL construida internamente
                peticion, timeout=self._timeout_seconds
            ) as respuesta:
                return bytes(respuesta.read())
        except urllib.error.URLError as exc:
            # URLError puede incluir la URL completa con la clave en el query
            # string: nunca se propaga, solo se registra el nombre de la clase.
            logger.warning("gemini_llamada_fallida", error=type(exc).__name__)
            raise LLMProviderError(START_FAILURE_MESSAGE) from None


def _build_body(messages: list[Message], *, max_tokens: int) -> dict:  # type: ignore[type-arg]
    system_parts = [{"text": m.content} for m in messages if m.role == _SYSTEM_ROLE]
    contents = []
    for m in messages:
        if m.role == _SYSTEM_ROLE:
            continue
        gemini_role = _GEMINI_MODEL_ROLE if m.role == _ASSISTANT_ROLE else m.role
        contents.append({"role": gemini_role, "parts": [{"text": m.content}]})

    body: dict = {  # type: ignore[type-arg]
        "contents": contents,
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    if system_parts:
        body["system_instruction"] = {"parts": system_parts}
    return body


def _parse_response(cuerpo: bytes, *, model: str) -> CompletionResult:
    try:
        datos = json.loads(cuerpo)
        texto = datos["candidates"][0]["content"]["parts"][0]["text"]
        uso = datos.get("usageMetadata") or {}
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise LLMProviderError(UNEXPECTED_RESPONSE_MESSAGE) from exc

    if not texto:
        raise LLMProviderError(UNEXPECTED_RESPONSE_MESSAGE)

    return CompletionResult(
        content=str(texto),
        model=str(datos.get("modelVersion", model)),
        input_tokens=int(uso.get("promptTokenCount", 0)),
        output_tokens=int(uso.get("candidatesTokenCount", 0)),
    )
