"""Validación del HTML de un mockup (ADR 0019). Fail-closed."""

from __future__ import annotations

import pytest

from app.domain.services import mockup_safety
from app.domain.services.mockup_safety import MockupValidationError, validate_mockup_html

_VALIDO = (
    "<!doctype html><html><head><meta charset='utf-8'>"
    "<style>body{font-family:Inter,system-ui;color:#1e2a44;background:#f6f4ef}"
    ".btn{background:#1e2a44;color:#fff;border-radius:8px;padding:8px}</style></head>"
    "<body><h1 style='color:#16213a'>Pantalla</h1>"
    "<button class='btn'>Guardar</button></body></html>"
)


def test_un_mockup_autocontenido_valido_pasa() -> None:
    assert validate_mockup_html(_VALIDO) == _VALIDO


def test_una_imagen_data_raster_esta_permitida() -> None:
    html = _VALIDO.replace("<h1", "<img src='data:image/png;base64,iVBORw0KGgo='/><h1")
    assert validate_mockup_html(html) == html


@pytest.mark.parametrize(
    "hostil",
    [
        "<html><body><script>alert(1)</script></body></html>",
        "<html><body><SCRIPT src='x'></SCRIPT></body></html>",
        "<html><body><button onclick='hack()'>x</button></body></html>",
        "<html><body onload='go()'>x</body></html>",
        "<html><head><link rel='stylesheet' href='styles.css'></head></html>",
        "<html><body><iframe src='about:blank'></iframe></body></html>",
        "<html><body><object data='x.swf'></object></body></html>",
        "<html><body><embed src='x'></body></html>",
        "<html><head><base href='/x'></head></html>",
        "<html><head><meta http-equiv='refresh' content='0;url=/x'></head></html>",
        "<html><body><img src='http://evil.example/x.png'></body></html>",
        "<html><body><img src='https://evil.example/x.png'></body></html>",
        "<html><body><img src='//evil.example/x.png'></body></html>",
        "<html><head><style>@import url('x.css');</style></head></html>",
        "<html><head><style>body{background:url(http://evil/x.png)}</style></head></html>",
        "<html><body><a href='javascript:steal()'>x</a></body></html>",
        "<html><body><a href='data:text/html,<b>x'>x</a></body></html>",
        "<html><body><img src='data:image/svg+xml,<svg onload=go()>'></body></html>",
    ],
)
def test_un_mockup_con_construccion_prohibida_se_rechaza(hostil: str) -> None:
    with pytest.raises(MockupValidationError):
        validate_mockup_html(hostil)


def test_un_mockup_vacio_se_rechaza() -> None:
    with pytest.raises(MockupValidationError):
        validate_mockup_html("   ")


def test_un_mockup_gigante_se_rechaza() -> None:
    enorme = "<html><body>" + "a" * (mockup_safety.MAX_MOCKUP_HTML_CHARS + 1) + "</body></html>"
    with pytest.raises(MockupValidationError):
        validate_mockup_html(enorme)


def test_el_texto_de_la_palabra_onda_no_se_confunde_con_un_manejador() -> None:
    # "onda" empieza por "on" pero no es un atributo `on*=`: no debe rechazarse.
    html = "<html><body><p>La onda del formulario es azul</p></body></html>"
    assert validate_mockup_html(html) == html
