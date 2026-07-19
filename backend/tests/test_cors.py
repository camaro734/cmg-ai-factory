"""CORS: exactamente los métodos que la API usa hoy, ni uno más.

La lista se enumera a mano en `main.py` en lugar de usar `"*"`. Estos tests
existen para que añadir un método sea una decisión consciente: si alguien
sustituye la lista por un comodín, o mete PUT/PATCH sin pensarlo, fallan.

CORS no es una defensa de servidor —un cliente que no sea un navegador lo
ignora—, así que estos tests no sustituyen a la autenticación: comprueban que
el frontend puede hablar con la API sin abrir la mano de más.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import ALLOWED_CORS_METHODS

ORIGEN = "http://localhost:3000"
OTRO_ORIGEN = "http://evil.invalid"


def _preflight(client: TestClient, metodo: str, ruta: str, origen: str = ORIGEN):
    return client.options(
        ruta,
        headers={
            "Origin": origen,
            "Access-Control-Request-Method": metodo,
            "Access-Control-Request-Headers": "X-API-Key,Content-Type",
        },
    )


def test_la_lista_de_metodos_es_explicita() -> None:
    """Nunca '*': un método nuevo debe verse en el diff."""
    assert ALLOWED_CORS_METHODS == ["GET", "POST", "DELETE", "OPTIONS"]
    assert "*" not in ALLOWED_CORS_METHODS


def test_preflight_de_post_workspaces(anonymous_client: TestClient) -> None:
    respuesta = _preflight(anonymous_client, "POST", "/api/v1/workspaces")

    assert respuesta.status_code == 200
    assert "POST" in respuesta.headers["access-control-allow-methods"]
    assert respuesta.headers["access-control-allow-origin"] == ORIGEN


def test_preflight_de_delete_workspaces(anonymous_client: TestClient) -> None:
    respuesta = _preflight(anonymous_client, "DELETE", "/api/v1/workspaces/erp--x--000000000000")

    assert respuesta.status_code == 200
    assert "DELETE" in respuesta.headers["access-control-allow-methods"]


def test_preflight_de_get(anonymous_client: TestClient) -> None:
    respuesta = _preflight(anonymous_client, "GET", "/api/v1/workspaces")

    assert respuesta.status_code == 200
    assert "GET" in respuesta.headers["access-control-allow-methods"]


@pytest.mark.parametrize("metodo", ["PUT", "PATCH", "HEAD", "TRACE"])
def test_metodos_no_permitidos_se_rechazan(anonymous_client: TestClient, metodo: str) -> None:
    """PUT y PATCH no existen en esta API y no deben anunciarse como válidos."""
    respuesta = _preflight(anonymous_client, metodo, "/api/v1/workspaces")

    assert respuesta.status_code == 400
    assert metodo not in respuesta.headers.get("access-control-allow-methods", "")


def test_un_origen_desconocido_no_recibe_permiso(anonymous_client: TestClient) -> None:
    """Los orígenes no se han ampliado: sigue solo el frontend de desarrollo."""
    respuesta = _preflight(anonymous_client, "POST", "/api/v1/workspaces", origen=OTRO_ORIGEN)

    assert respuesta.headers.get("access-control-allow-origin") != OTRO_ORIGEN


def test_el_preflight_no_sustituye_a_la_autenticacion(anonymous_client: TestClient) -> None:
    """Que el preflight pase no significa que la petición real esté permitida."""
    assert _preflight(anonymous_client, "POST", "/api/v1/workspaces").status_code == 200
    assert anonymous_client.post("/api/v1/workspaces", json={}).status_code == 401
