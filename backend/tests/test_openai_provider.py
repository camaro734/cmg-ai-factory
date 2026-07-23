"""Pruebas del `OpenAIProvider` con la red mockeada.

Ninguna prueba sale a la red: se sustituye `urllib.request.urlopen` por un
sustituto que registra la petición y devuelve —o lanza— lo que la prueba
prepara. Además del contrato del puerto (éxito con tokens reales, error de red
traducido sin filtrar la clave), se fija el parámetro de límite de tokens:
la API rechaza `max_tokens` en los modelos de razonamiento (gpt-5.x, o-series)
con un 400 `unsupported_parameter`, así que el cuerpo debe llevar siempre
`max_completion_tokens` — que aceptan todos los modelos de chat.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from app.domain.ports.llm_provider import LLMProviderError, Message
from app.infrastructure.llm import openai_provider
from app.infrastructure.llm.openai_provider import (
    START_FAILURE_MESSAGE,
    UNEXPECTED_RESPONSE_MESSAGE,
    OpenAIProvider,
)

SECRETO = "sk-proj-secreto-que-no-debe-filtrarse-jamas"


class _FakeRespuesta:
    """Sustituto mínimo de la respuesta de `urlopen` como context manager."""

    def __init__(self, cuerpo: bytes) -> None:
        self._cuerpo = cuerpo

    def __enter__(self) -> _FakeRespuesta:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._cuerpo


def _respuesta_ok(texto: str = "Revisado.", *, entrada: int = 11, salida: int = 7) -> bytes:
    return json.dumps(
        {
            "choices": [{"message": {"content": texto}}],
            "model": "gpt-5.2-2025-12-11",
            "usage": {"prompt_tokens": entrada, "completion_tokens": salida},
        }
    ).encode()


def _urlopen_falso(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cuerpo: bytes | None = None,
    error: Exception | None = None,
) -> list[urllib.request.Request]:
    """Sustituye `urlopen` y devuelve la lista donde se registran las peticiones."""
    peticiones: list[urllib.request.Request] = []

    def falso(peticion: urllib.request.Request, timeout: float) -> _FakeRespuesta:
        peticiones.append(peticion)
        if error is not None:
            raise error
        assert cuerpo is not None
        return _FakeRespuesta(cuerpo)

    monkeypatch.setattr(urllib.request, "urlopen", falso)
    return peticiones


async def test_el_limite_viaja_como_max_completion_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peticiones = _urlopen_falso(monkeypatch, cuerpo=_respuesta_ok())
    proveedor = OpenAIProvider(api_key=SECRETO)

    await proveedor.complete(
        [Message(role="user", content="Revisa esto.")], model="gpt-5.2", max_tokens=1234
    )

    (peticion,) = peticiones
    enviado = json.loads(peticion.data)
    assert enviado["max_completion_tokens"] == 1234
    # `max_tokens` no puede viajar: los modelos gpt-5.x lo rechazan con un 400.
    assert "max_tokens" not in enviado


async def test_complete_devuelve_contenido_y_tokens_reales(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _urlopen_falso(monkeypatch, cuerpo=_respuesta_ok("Todo correcto.", entrada=123, salida=45))
    proveedor = OpenAIProvider(api_key=SECRETO)

    resultado = await proveedor.complete(
        [Message(role="user", content="Revisa esto.")], model="gpt-5.2"
    )

    assert resultado.content == "Todo correcto."
    assert resultado.model == "gpt-5.2-2025-12-11"
    # Los tokens salen tal cual del `usage` de la API, no de un cálculo propio.
    assert resultado.input_tokens == 123
    assert resultado.output_tokens == 45


def _error_http(
    status: int, cuerpo: bytes | None, *, reason: str = "Error"
) -> urllib.error.HTTPError:
    fp = io.BytesIO(cuerpo) if cuerpo is not None else None
    return urllib.error.HTTPError(openai_provider.API_URL, status, reason, None, fp)


async def test_error_http_propaga_el_mensaje_de_la_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # El caso que costó dos días: la API dice exactamente qué rechazó, y ese
    # motivo debe viajar en el `LLMProviderError` — no un `HTTPError` mudo.
    mensaje_api = (
        "Unsupported parameter: 'max_tokens' is not supported with this model. "
        "Use 'max_completion_tokens' instead."
    )
    cuerpo = json.dumps({"error": {"message": mensaje_api, "type": "invalid_request_error"}})
    _urlopen_falso(monkeypatch, error=_error_http(400, cuerpo.encode()))
    proveedor = OpenAIProvider(api_key=SECRETO)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gpt-5.2")

    assert "HTTP 400" in str(exc.value)
    assert mensaje_api in str(exc.value)


async def test_error_http_con_cuerpo_no_json_viaja_acotado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Un cuerpo que no es el JSON habitual (una pasarela intermedia, un HTML de
    # error) también es diagnóstico: viaja crudo pero acotado al tope.
    _urlopen_falso(monkeypatch, error=_error_http(502, b"<html>Bad gateway" + b"x" * 2000))
    proveedor = OpenAIProvider(api_key=SECRETO)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gpt-5.2")

    assert "HTTP 502" in str(exc.value)
    assert "Bad gateway" in str(exc.value)
    assert len(str(exc.value)) <= openai_provider.MAX_ERROR_DETAIL_CHARS + 60


async def test_error_http_nunca_filtra_la_clave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ni aunque la API citara la clave en el cuerpo o en el texto de estado.
    cuerpo = json.dumps({"error": {"message": f"clave inválida: {SECRETO}"}})
    _urlopen_falso(
        monkeypatch, error=_error_http(401, cuerpo.encode(), reason=f"Unauthorized {SECRETO}")
    )
    proveedor = OpenAIProvider(api_key=SECRETO)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gpt-5.2")

    assert SECRETO not in str(exc.value)
    assert "redactada" in str(exc.value)


async def test_error_http_sin_cuerpo_usa_el_texto_de_estado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _urlopen_falso(monkeypatch, error=_error_http(400, None, reason="Bad Request"))
    proveedor = OpenAIProvider(api_key=SECRETO)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gpt-5.2")

    assert "HTTP 400" in str(exc.value)
    assert "Bad Request" in str(exc.value)


async def test_error_de_red_sin_respuesta_mantiene_el_mensaje_fijo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Sin respuesta de la API (DNS, timeout) no hay cuerpo que propagar: el
    # mensaje fijo de siempre, sin URL ni clave.
    _urlopen_falso(monkeypatch, error=urllib.error.URLError(f"dns caído key={SECRETO}"))
    proveedor = OpenAIProvider(api_key=SECRETO)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gpt-5.2")

    assert str(exc.value) == START_FAILURE_MESSAGE
    assert SECRETO not in str(exc.value)


async def test_respuesta_irreconocible_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _urlopen_falso(monkeypatch, cuerpo=b'{"sin": "choices"}')
    proveedor = OpenAIProvider(api_key=SECRETO)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gpt-5.2")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


def test_repr_no_filtra_la_clave() -> None:
    proveedor = OpenAIProvider(api_key=SECRETO)
    assert SECRETO not in repr(proveedor)
    assert "redactado" in repr(proveedor)
