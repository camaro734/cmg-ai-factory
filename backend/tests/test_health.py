from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_es_publico_y_devuelve_ok(anonymous_client: TestClient) -> None:
    response = anonymous_client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_no_revela_version_ni_entorno(anonymous_client: TestClient) -> None:
    """Sin credenciales, sondear el puerto no debe dar información de la instancia."""
    body = anonymous_client.get("/health").json()

    assert "version" not in body
    assert "environment" not in body
