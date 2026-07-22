"""Pruebas del GeminiProvider con HTTP mockeado.

Ninguna prueba sale a la red: se sustituye `urllib.request.urlopen` por una
función falsa que registra las peticiones y devuelve —o lanza— lo que la
prueba prepara. Se cubren éxito con conteo de tokens, mapeo de roles, errores
de red traducidos sin filtrar la clave y respuestas de formato inesperado.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from app.domain.ports.llm_provider import LLMProviderError, Message
from app.infrastructure.llm.gemini_provider import (
    START_FAILURE_MESSAGE,
    UNEXPECTED_RESPONSE_MESSAGE,
    GeminiProvider,
)

SECRETO = "AIza-secreto-que-no-debe-filtrarse-jamas"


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
            "candidates": [
                {"content": {"parts": [{"text": texto}], "role": "model"}}
            ],
            "usageMetadata": {
                "promptTokenCount": entrada,
                "candidatesTokenCount": salida,
                "totalTokenCount": entrada + salida,
            },
            "modelVersion": "gemini-2.0-flash-001",
        }
    ).encode("utf-8")


def _proveedor_con(monkeypatch: pytest.MonkeyPatch, fake: _FakeUrlOpen) -> GeminiProvider:
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return GeminiProvider(api_key=SECRETO)


# --- Éxito -------------------------------------------------------------------


async def test_complete_devuelve_contenido_y_tokens_reales(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes("Revisado.", entrada=123, salida=45))
    proveedor = _proveedor_con(monkeypatch, fake)

    resultado = await proveedor.complete(
        [Message(role="user", content="Revisa esto.")], model="gemini-3.1-pro-preview"
    )

    assert resultado.content == "Revisado."
    assert resultado.input_tokens == 123
    assert resultado.output_tokens == 45


async def test_modelo_sale_del_campo_model_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    resultado = await proveedor.complete(
        [Message(role="user", content="Hola.")], model="gemini-m"
    )

    assert resultado.model == "gemini-2.0-flash-001"


# --- Construcción de la petición ---------------------------------------------


async def test_clave_va_en_la_url_no_en_cabecera_authorization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete([Message(role="user", content="Hola.")], model="gemini-m")

    (peticion,) = fake.peticiones
    assert f"key={SECRETO}" in peticion.full_url
    assert peticion.get_header("Authorization") is None


async def test_system_va_en_system_instruction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete(
        [
            Message(role="system", content="Eres un revisor riguroso."),
            Message(role="user", content="Revisa."),
        ],
        model="gemini-m",
    )

    (peticion,) = fake.peticiones
    body = json.loads(peticion.data)
    assert body["system_instruction"] == {"parts": [{"text": "Eres un revisor riguroso."}]}
    assert all(c["role"] != "system" for c in body["contents"])
    assert body["contents"] == [{"role": "user", "parts": [{"text": "Revisa."}]}]


async def test_varios_system_se_convierten_en_multiples_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete(
        [
            Message(role="system", content="Regla uno."),
            Message(role="system", content="Regla dos."),
            Message(role="user", content="Hola."),
        ],
        model="gemini-m",
    )

    (peticion,) = fake.peticiones
    body = json.loads(peticion.data)
    assert body["system_instruction"]["parts"] == [
        {"text": "Regla uno."},
        {"text": "Regla dos."},
    ]


async def test_sin_system_no_hay_system_instruction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete([Message(role="user", content="Hola.")], model="gemini-m")

    (peticion,) = fake.peticiones
    body = json.loads(peticion.data)
    assert "system_instruction" not in body


async def test_rol_assistant_se_convierte_en_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=_respuesta_bytes())
    proveedor = _proveedor_con(monkeypatch, fake)

    await proveedor.complete(
        [
            Message(role="user", content="Hola."),
            Message(role="assistant", content="Respuesta previa."),
            Message(role="user", content="Continúa."),
        ],
        model="gemini-m",
    )

    (peticion,) = fake.peticiones
    body = json.loads(peticion.data)
    roles = [c["role"] for c in body["contents"]]
    assert roles == ["user", "model", "user"]


# --- Errores -----------------------------------------------------------------


async def test_error_de_red_se_traduce_sin_filtrar_secreto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = urllib.error.URLError(f"500 con clave {SECRETO} en la URL")
    fake = _FakeUrlOpen(error=error)
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gemini-m")

    assert str(exc.value) == START_FAILURE_MESSAGE
    assert SECRETO not in str(exc.value)


async def test_candidatos_vacios_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cuerpo_malo = json.dumps({"candidates": []}).encode("utf-8")
    fake = _FakeUrlOpen(cuerpo=cuerpo_malo)
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gemini-m")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


async def test_texto_vacio_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cuerpo = json.dumps(
        {"candidates": [{"content": {"parts": [{"text": ""}], "role": "model"}}]}
    ).encode("utf-8")
    fake = _FakeUrlOpen(cuerpo=cuerpo)
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gemini-m")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


async def test_json_invalido_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeUrlOpen(cuerpo=b"no es json")
    proveedor = _proveedor_con(monkeypatch, fake)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="gemini-m")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


def test_repr_no_filtra_la_clave() -> None:
    proveedor = GeminiProvider(api_key=SECRETO)
    assert SECRETO not in repr(proveedor)
    assert "redactado" in repr(proveedor)
