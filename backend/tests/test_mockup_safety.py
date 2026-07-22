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
        "<html><body><img srcset='https://evil.example/x.png 2x'></body></html>",
        '<html><body><div style="background:url(https://evil/x.png)"></div></body></html>',
        "<html><body><form action='https://evil/post'></form></body></html>",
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


# --- Falsos positivos corregidos: URLs que NO descargan nada (ADR 0019) ------
#
# Caso real del estreno del Diseñador (rama ai/task/830a75c8…): el modelo generó
# un mockup autocontenido con iconos SVG EN LÍNEA, cada uno con
# `xmlns="http://www.w3.org/2000/svg"`. La versión anterior rechazaba cualquier
# `http://` en cualquier posición y lo tomaba por "recurso externo", cuando un
# namespace XML no se descarga. Estos casos DEBEN aceptarse.

_MOCKUP_CON_SVG_EN_LINEA = (
    "<!doctype html><html lang='es'><head><meta charset='utf-8'>"
    "<style>body{font-family:Inter,system-ui;color:#1e2a44;background:#f6f4ef}</style></head>"
    "<body><h1 style='color:#16213a'>Entrar</h1>"
    "<svg width='22' height='22' viewBox='0 0 22 22' fill='none' "
    "xmlns='http://www.w3.org/2000/svg' aria-hidden='true'>"
    "<path d='M1 1h20v20H1z' fill='#5ec9b7'/></svg>"
    "<a href='#'>¿Olvidaste tu contraseña?</a></body></html>"
)


@pytest.mark.parametrize(
    "inocuo",
    [
        # El caso real: SVG en línea con su namespace.
        _MOCKUP_CON_SVG_EN_LINEA,
        # Namespace XHTML en <html>: tampoco se descarga.
        "<!doctype html><html xmlns='http://www.w3.org/1999/xhtml'><body>Hola</body></html>",
        # Enlace de navegación: el sandbox ya bloquea navegar; no descarga nada.
        "<html><body><a href='https://cmg.example'>web</a></body></html>",
        # URL en un comentario o en el texto: no es un recurso.
        "<html><body><!-- ver https://ejemplo.com --><p>http://no-descarga</p></body></html>",
    ],
)
def test_una_url_que_no_descarga_recurso_se_acepta(inocuo: str) -> None:
    assert validate_mockup_html(inocuo) == inocuo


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
