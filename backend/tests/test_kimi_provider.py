"""Pruebas del KimiProvider con HTTP mockeado.

Ninguna prueba sale a la red: se sustituye `urllib.request.urlopen` por una
función falsa que registra las peticiones y devuelve —o lanza— lo que la
prueba prepara. Se cubren éxito con conteo de tokens, URL y cabecera de
autenticación, errores de red traducidos sin filtrar la clave y respuestas
de formato inesperado.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from app.domain.ports.llm_provider import LLMProviderError, Message
from app.infrastructure.llm.kimi_provider import (
    API_URL,
    START_FAILURE_MESSAGE,
    UNEXPECTED_RESPONSE_MESSAGE,
    KimiProvider,
)

SECRETO = "sk-kimi-secreto-que-no-debe-filtrarse-jamas"


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: Any) -> None:
        pass


class _FakeUrlOpen:
    def __init__(self, *, cuerpo: bytes = b"", error: Exception | None = None) -> None:
        self._cuerpo = cuerpo
        self._error = error
        self.peticiones: list[urllib.request.Request] = []

    def __call__(self, peticion: urllib.request.Request, *, timeout: int) -> _FakeResponse:
        self.peticiones.append(peticion)
        if self._error is not None:
            raise self._error
        return _FakeResponse(self._cuerpo)


def _respuesta_bytes(
    texto: str = "Respuesta.", *, entrada: int = 10, salida: int = 5
) -> bytes:
    return json.dumps(
        {
            "choices": [{"message": {"role": "assistant", "content": texto}}],
            "usage": {
                "prompt_tokens": entrada,
                "completion_tokens": salida,
                "total_tokens": entrada + salida,
            },
            "model": "kimi-k2.5",
        }
    ).encode("utf-8")


def _proveedor_con(monkeypatch: pytest.MonkeyPatch, fake: _FakeUrlOpen) -> KimiProvider:
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return KimiProvider(api_key=SECRETO)


# --- Éxito -------------------------------------------------------------------


async def test_complete_devuelve_contenido_y_tokens_reales(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes("Revisado.", entrada=100, salida=30))
    proveedor = _proveedor_con(monkeypatch, fake)

    resultado = await proveedor.complete(
        [Message(role="user", content="Revisa.")], model="kimi-k2.5"
    )

    assert resultado.content == "Revisado."
    assert resultado.input_tokens == 100
    assert resultado.output_tokens == 30


async def test_modelo_sale_de_la_respuesta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    resultado = await proveedor.complete(
        [Message(role="user", content="Hola.")], model="kimi-k2.5"
    )

    assert resultado.model == "kimi-k2.5"


# --- Construcción de la petición ---------------------------------------------


async def test_usa_la_url_de_moonshot_internacional(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete([Message(role="user", content="Hola.")], model="kimi-k2.5")

    (peticion,) = fake.peticiones
    assert peticion.full_url == API_URL
    assert "moonshot.ai" in peticion.full_url


async def test_clave_va_en_cabecera_bearer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete([Message(role="user", content="Hola.")], model="kimi-k2.5")

    (peticion,) = fake.peticiones
    assert peticion.get_header("Authorization") == f"Bearer {SECRETO}"


async def test_mensajes_se_envian_con_rol_y_contenido(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete(
        [
            Message(role="system", content="Reglas."),
            Message(role="user", content="Pregunta."),
        ],
        model="kimi-k2.5",
    )

    (peticion,) = fake.peticiones
    body = json.loads(peticion.data)
    assert body["messages"] == [
        {"role": "system", "content": "Reglas."},
        {"role": "user", "content": "Pregunta."},
    ]


# --- Errores -----------------------------------------------------------------


async def test_error_de_red_se_traduce_sin_filtrar_secreto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = urllib.error.URLError(f"error con clave {SECRETO}")
    fake = _FakeUrlOpen(error=error)
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="kimi-k2.5")

    assert str(exc.value) == START_FAILURE_MESSAGE
    assert SECRETO not in str(exc.value)


async def test_choices_vacios_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cuerpo_malo = json.dumps({"choices": []}).encode("utf-8")
    fake = _FakeUrlOpen(cuerpo=cuerpo_malo)
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="kimi-k2.5")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


async def test_json_invalido_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=b"no es json")
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="kimi-k2.5")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


def test_repr_no_filtra_la_clave() -> None:
    proveedor = KimiProvider(api_key=SECRETO)
    assert SECRETO not in repr(proveedor)
    assert "redactado" in repr(proveedor)
