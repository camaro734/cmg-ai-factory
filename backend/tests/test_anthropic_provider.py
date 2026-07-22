"""Pruebas del `AnthropicProvider` con el SDK mockeado.

Ninguna prueba sale a la red: se sustituye `anthropic.Anthropic` por un cliente
falso que registra lo que se le pide y devuelve —o lanza— lo que la prueba
prepara. Se cubren los casos que exige el contrato del puerto: éxito con conteo
de tokens real, error del proveedor traducido sin filtrar secretos, y el mapeo
del rol "system" al parámetro `system` de la API.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import anthropic
import pytest
from anthropic.types import TextBlock

from app.domain.ports.llm_provider import LLMProviderError, Message
from app.infrastructure.llm.anthropic_provider import (
    REQUEST_TIMEOUT_SECONDS,
    START_FAILURE_MESSAGE,
    UNEXPECTED_RESPONSE_MESSAGE,
    AnthropicProvider,
    request_timeout_seconds,
)

SECRETO = "sk-ant-secreto-que-no-debe-filtrarse-jamas"


class _FakeMessages:
    """Sustituto de `client.messages`. Registra la última llamada a `create`."""

    def __init__(self, *, respuesta: Any = None, error: Exception | None = None) -> None:
        self._respuesta = respuesta
        self._error = error
        self.llamadas: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.llamadas.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._respuesta


class _FakeAnthropic:
    """Sustituto de `anthropic.Anthropic`. No toca la red ni valida la clave."""

    def __init__(self, mensajes: _FakeMessages, **_: Any) -> None:
        self.messages = mensajes
        self.timeouts: list[float] = []

    def with_options(self, *, timeout: float, **_: Any) -> _FakeAnthropic:
        """Registra el timeout por petición y devuelve el mismo cliente falso."""
        self.timeouts.append(timeout)
        return self


def _respuesta(texto: str = "Todo correcto.", *, entrada: int = 11, salida: int = 7) -> Any:
    """Una respuesta con la forma mínima que `_parse_message` lee del SDK."""
    return SimpleNamespace(
        content=[TextBlock(type="text", text=texto, citations=None)],
        model="claude-opus-4-8",
        usage=SimpleNamespace(input_tokens=entrada, output_tokens=salida),
    )


def _proveedor_con(monkeypatch: pytest.MonkeyPatch, mensajes: _FakeMessages) -> AnthropicProvider:
    """Construye el proveedor con el SDK sustituido por el cliente falso."""
    monkeypatch.setattr(
        anthropic,
        "Anthropic",
        lambda **kwargs: _FakeAnthropic(mensajes, **kwargs),
    )
    return AnthropicProvider(api_key=SECRETO)


def test_el_timeout_es_el_base_para_peticiones_pequenas() -> None:
    # Una petición ≤ 4096 tokens (CTO, JSON corto) mantiene el timeout de siempre.
    assert request_timeout_seconds(4096) == REQUEST_TIMEOUT_SECONDS
    assert request_timeout_seconds(1000) == REQUEST_TIMEOUT_SECONDS


def test_el_timeout_crece_con_max_tokens() -> None:
    # Una respuesta grande (el mockup del Diseñador) necesita más que 60 s: el
    # timeout escala con los tokens extra, sin cortar la generación.
    grande = request_timeout_seconds(12_000)
    assert grande > REQUEST_TIMEOUT_SECONDS
    # 60 + ceil((12000-4096)/40) = 60 + 198 = 258.
    assert grande == 258


async def test_una_peticion_grande_usa_un_timeout_mayor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mensajes = _FakeMessages(respuesta=_respuesta())
    proveedor = _proveedor_con(monkeypatch, mensajes)
    cliente = proveedor._client  # el cliente falso registra los timeouts por petición

    await proveedor.complete(
        [Message(role="user", content="Diseña una pantalla.")],
        model="claude-sonnet-4-6",
        max_tokens=12_000,
    )

    assert cliente.timeouts == [258]  # type: ignore[attr-defined]


async def test_complete_devuelve_contenido_y_tokens_reales(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mensajes = _FakeMessages(respuesta=_respuesta("Revisado.", entrada=123, salida=45))
    proveedor = _proveedor_con(monkeypatch, mensajes)

    resultado = await proveedor.complete(
        [Message(role="user", content="Revisa esto.")], model="claude-opus-4-8"
    )

    assert resultado.content == "Revisado."
    assert resultado.model == "claude-opus-4-8"
    # Los tokens salen tal cual del `usage` de la API, no de un cálculo propio.
    assert resultado.input_tokens == 123
    assert resultado.output_tokens == 45


async def test_el_rol_system_viaja_en_el_parametro_system(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mensajes = _FakeMessages(respuesta=_respuesta())
    proveedor = _proveedor_con(monkeypatch, mensajes)

    await proveedor.complete(
        [
            Message(role="system", content="Eres un revisor riguroso."),
            Message(role="user", content="Revisa esto."),
        ],
        model="claude-opus-4-8",
    )

    (llamada,) = mensajes.llamadas
    # El "system" NO va como mensaje, sino en el parámetro `system`.
    assert llamada["system"] == "Eres un revisor riguroso."
    assert llamada["messages"] == [{"role": "user", "content": "Revisa esto."}]
    assert all(m["role"] != "system" for m in llamada["messages"])


async def test_varios_system_se_unen_y_sin_system_se_omite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mensajes = _FakeMessages(respuesta=_respuesta())
    proveedor = _proveedor_con(monkeypatch, mensajes)

    await proveedor.complete(
        [
            Message(role="system", content="Regla uno."),
            Message(role="system", content="Regla dos."),
            Message(role="user", content="Hola."),
        ],
        model="claude-opus-4-8",
    )
    await proveedor.complete([Message(role="user", content="Hola.")], model="claude-opus-4-8")

    con_system, sin_system = mensajes.llamadas
    assert con_system["system"] == "Regla uno.\n\nRegla dos."
    # Sin ningún "system", el parámetro se omite (nunca una cadena vacía).
    assert sin_system["system"] is anthropic.omit


async def test_error_del_sdk_se_traduce_sin_filtrar_secreto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Una excepción del SDK cuyo texto lleva la clave y un cuerpo crudo: nada de
    # eso puede acabar en el `LLMProviderError`.
    error = anthropic.AnthropicError(f"401 body={{'key': '{SECRETO}'}}")
    mensajes = _FakeMessages(error=error)
    proveedor = _proveedor_con(monkeypatch, mensajes)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="claude-opus-4-8")

    assert str(exc.value) == START_FAILURE_MESSAGE
    assert SECRETO not in str(exc.value)


async def test_respuesta_sin_texto_es_error_de_forma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vacia = SimpleNamespace(
        content=[],
        model="claude-opus-4-8",
        usage=SimpleNamespace(input_tokens=1, output_tokens=0),
    )
    mensajes = _FakeMessages(respuesta=vacia)
    proveedor = _proveedor_con(monkeypatch, mensajes)

    with pytest.raises(LLMProviderError) as exc:
        await proveedor.complete([Message(role="user", content="Hola.")], model="claude-opus-4-8")

    assert str(exc.value) == UNEXPECTED_RESPONSE_MESSAGE


async def test_rol_no_admitido_se_rechaza_antes_de_la_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mensajes = _FakeMessages(respuesta=_respuesta())
    proveedor = _proveedor_con(monkeypatch, mensajes)

    with pytest.raises(LLMProviderError):
        await proveedor.complete(
            [Message(role="herramienta", content="x")], model="claude-opus-4-8"
        )

    # Se rechazó sin llegar a llamar al SDK.
    assert mensajes.llamadas == []


def test_repr_no_filtra_la_clave() -> None:
    # No hace falta mockear: el constructor del SDK no toca la red, y aunque lo
    # hiciera, el `repr` es lo único que se comprueba.
    proveedor = AnthropicProvider(api_key=SECRETO)
    assert SECRETO not in repr(proveedor)
    assert "redactado" in repr(proveedor)
