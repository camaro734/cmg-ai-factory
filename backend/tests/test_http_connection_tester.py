"""Pruebas del `HttpConnectionTester`, con la red interceptada.

No sale a Internet: se sustituye `urllib.request.urlopen` por un doble que
captura la `Request` construida y devuelve —o lanza— lo que la prueba prepara.
Así se comprueba que el perfil de cada proveedor produce la petición correcta
(URL de comprobación y cabecera de autenticación) y que cada estado HTTP se
traduce al vocabulario fijo de `ConnectionTestOutcome`, sin filtrar la
credencial ni el cuerpo de la respuesta.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from typing import Any

import pytest

from app.domain.entities.ai_provider import AIProviderId
from app.infrastructure.ai_providers import http_connection_tester
from app.infrastructure.ai_providers.http_connection_tester import (
    SUCCESS_DETAIL,
    UNAUTHORIZED_DETAIL,
    UNEXPECTED_STATUS_DETAIL,
    UNREACHABLE_DETAIL,
    HttpConnectionTester,
)

CLAVE = "sk-ant-secreta-de-prueba-0000"


class _FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def _patch_urlopen(
    monkeypatch: pytest.MonkeyPatch,
    *,
    status: int | None = None,
    error: Exception | None = None,
) -> list[urllib.request.Request]:
    """Sustituye urlopen; devuelve la lista donde se acumulan las peticiones."""
    capturadas: list[urllib.request.Request] = []

    def fake_urlopen(request: urllib.request.Request, *, timeout: float) -> Any:
        capturadas.append(request)
        if error is not None:
            raise error
        assert status is not None
        return _FakeResponse(status)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return capturadas


async def test_anthropic_usa_su_perfil_de_modelos_con_x_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capturadas = _patch_urlopen(monkeypatch, status=200)
    tester = HttpConnectionTester()

    outcome = await tester.test(
        AIProviderId.ANTHROPIC,
        credential=CLAVE,
        base_url="https://api.anthropic.com/v1",
        model="claude-sonnet-4-5",
        timeout_seconds=5,
    )

    assert outcome.success is True
    assert outcome.detail == SUCCESS_DETAIL

    (request,) = capturadas
    # Endpoint de modelos, de solo lectura.
    assert request.full_url == "https://api.anthropic.com/v1/models"
    # Anthropic autentica con x-api-key (no Bearer) y exige la versión de API.
    assert request.get_header("X-api-key") == CLAVE
    assert request.get_header("Anthropic-version") == "2023-06-01"
    assert request.get_header("Authorization") is None
    assert request.get_method() == "GET"


async def test_openai_usa_bearer(monkeypatch: pytest.MonkeyPatch) -> None:
    capturadas = _patch_urlopen(monkeypatch, status=200)
    tester = HttpConnectionTester()

    outcome = await tester.test(
        AIProviderId.OPENAI,
        credential="sk-openai-xxxx",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        timeout_seconds=5,
    )

    assert outcome.success is True
    (request,) = capturadas
    assert request.full_url == "https://api.openai.com/v1/models"
    assert request.get_header("Authorization") == "Bearer sk-openai-xxxx"


async def test_401_se_traduce_a_no_autorizada(monkeypatch: pytest.MonkeyPatch) -> None:
    error = urllib.error.HTTPError(
        url="https://api.anthropic.com/v1/models",
        code=401,
        msg="Unauthorized",
        hdrs=None,
        fp=None,  # type: ignore[arg-type]
    )
    _patch_urlopen(monkeypatch, error=error)
    tester = HttpConnectionTester()

    outcome = await tester.test(
        AIProviderId.ANTHROPIC,
        credential=CLAVE,
        base_url="https://api.anthropic.com/v1",
        model=None,
        timeout_seconds=5,
    )

    assert outcome.success is False
    assert outcome.detail == UNAUTHORIZED_DETAIL
    # Ni la credencial ni un cuerpo crudo viajan en el detalle.
    assert CLAVE not in outcome.detail


async def test_estado_inesperado_se_traduce(monkeypatch: pytest.MonkeyPatch) -> None:
    error = urllib.error.HTTPError(
        url="https://api.anthropic.com/v1/models",
        code=500,
        msg="boom",
        hdrs=None,
        fp=None,  # type: ignore[arg-type]
    )
    _patch_urlopen(monkeypatch, error=error)
    tester = HttpConnectionTester()

    outcome = await tester.test(
        AIProviderId.ANTHROPIC,
        credential=CLAVE,
        base_url="https://api.anthropic.com/v1",
        model=None,
        timeout_seconds=5,
    )

    assert outcome.success is False
    assert outcome.detail == UNEXPECTED_STATUS_DETAIL


async def test_proveedor_inalcanzable_se_traduce(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_urlopen(monkeypatch, error=urllib.error.URLError("sin ruta al host"))
    tester = HttpConnectionTester()

    outcome = await tester.test(
        AIProviderId.ANTHROPIC,
        credential=CLAVE,
        base_url="https://api.anthropic.com/v1",
        model=None,
        timeout_seconds=5,
    )

    assert outcome.success is False
    assert outcome.detail == UNREACHABLE_DETAIL


async def test_sin_url_base_no_intenta_conectar(monkeypatch: pytest.MonkeyPatch) -> None:
    capturadas = _patch_urlopen(monkeypatch, status=200)
    tester = HttpConnectionTester()

    outcome = await tester.test(
        AIProviderId.ANTHROPIC,
        credential=CLAVE,
        base_url=None,
        model=None,
        timeout_seconds=5,
    )

    assert outcome.success is False
    assert capturadas == []  # ni siquiera se construyó una petición


def test_el_modulo_expone_urlopen_para_poder_interceptarlo() -> None:
    # Guard: el test parchea urllib.request.urlopen; si el módulo dejara de
    # usarlo (p. ej. cambiando a httpx), estas pruebas quedarían ciegas.
    assert hasattr(http_connection_tester.urllib.request, "urlopen")
