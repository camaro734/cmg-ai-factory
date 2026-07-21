"""API de administración de Proveedores de IA: la clave nunca sale al cliente.

Levanta la app real con el cofre de credenciales activado (clave maestra y rutas
en `tmp_path`, nunca bajo /opt) y ejercita el ciclo por HTTP para "anthropic" y
"openai": guardar la credencial, consultarla y probar la conexión. En NINGUNA
respuesta puede aparecer la credencial completa; lo que sí se expone es la pista
(los últimos 4 caracteres) y el resto de metadatos no sensibles.
"""

from __future__ import annotations

import json
import secrets
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.domain.entities.role import Role
from app.main import create_app

SECRETO_ANTHROPIC = "sk-ant-api03-SECRETO-COMPLETO-que-no-debe-salir-JAMAS-1234"
SECRETO_OPENAI = "sk-openai-SECRETO-COMPLETO-que-no-debe-salir-JAMAS-5678"


@pytest.fixture
def admin_client_con_cofre(
    monkeypatch: pytest.MonkeyPatch, api_keys: dict[Role, str], tmp_path: Path
) -> Iterator[TestClient]:
    """Cliente admin contra una app con el cofre de credenciales activado."""
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps(
            [{"principal_id": "test-admin", "role": "admin", "key": api_keys[Role.ADMIN]}]
        ),
    )
    # Clave maestra válida (decodifica a >= 32 bytes) generada al vuelo.
    monkeypatch.setenv("AFA_CREDENTIALS_MASTER_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("AFA_AI_PROVIDER_STATE_PATH", str(tmp_path / "providers"))
    monkeypatch.setenv("AFA_AI_PROVIDER_CREDENTIALS_PATH", str(tmp_path / "credentials"))
    monkeypatch.setenv("AFA_AI_PROVIDER_AUDIT_LOG_PATH", str(tmp_path / "audit"))

    with TestClient(create_app()) as client:
        client.headers["X-API-Key"] = api_keys[Role.ADMIN]
        yield client


def _sin_secretos(payload: Any, *secretos: str) -> None:
    """Afirma que ningún secreto aparece, entero, en el JSON serializado."""
    serializado = json.dumps(payload)
    for secreto in secretos:
        assert secreto not in serializado


def test_guardar_y_consultar_no_devuelve_la_clave_pero_si_la_pista(
    admin_client_con_cofre: TestClient,
) -> None:
    client = admin_client_con_cofre

    # Alta de la credencial de Anthropic.
    respuesta = client.put(
        "/api/v1/admin/ai-providers/anthropic/credential",
        json={"secret": SECRETO_ANTHROPIC},
    )
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()

    _sin_secretos(cuerpo, SECRETO_ANTHROPIC)
    assert cuerpo["has_credential"] is True
    assert cuerpo["credential_hint"] == SECRETO_ANTHROPIC[-4:]
    # La pista es SOLO el final: el cuerpo de la clave no está.
    assert SECRETO_ANTHROPIC[:-4] not in json.dumps(cuerpo)

    # La consulta individual tampoco filtra la clave.
    detalle = client.get("/api/v1/admin/ai-providers/anthropic")
    assert detalle.status_code == 200
    _sin_secretos(detalle.json(), SECRETO_ANTHROPIC)
    assert detalle.json()["credential_hint"] == SECRETO_ANTHROPIC[-4:]

    # El listado completo tampoco.
    listado = client.get("/api/v1/admin/ai-providers")
    assert listado.status_code == 200
    _sin_secretos(listado.json(), SECRETO_ANTHROPIC)


def test_ciclo_por_http_para_openai_incluida_la_prueba_de_conexion(
    admin_client_con_cofre: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = admin_client_con_cofre

    # Guardar y activar.
    client.put(
        "/api/v1/admin/ai-providers/openai/credential",
        json={"secret": SECRETO_OPENAI},
    )
    activar = client.put(
        "/api/v1/admin/ai-providers/openai",
        json={
            "enabled": True,
            "display_name": "OpenAI",
            "base_url": "https://api.openai.com/v1",
            "default_model": "gpt-4o-mini",
            "timeout_seconds": 5,
            "max_retries": 0,
        },
    )
    assert activar.status_code == 200
    assert activar.json()["enabled"] is True

    # Probar conexión con la red interceptada (200 OK), sin salir a Internet.
    class _FakeResponse:
        status = 200

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *_: object) -> None:
            return None

    def fake_urlopen(request: urllib.request.Request, *, timeout: float) -> _FakeResponse:
        # La credencial guardada viaja en la cabecera saliente, nunca de vuelta.
        assert request.get_header("Authorization") == f"Bearer {SECRETO_OPENAI}"
        return _FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    prueba = client.post("/api/v1/admin/ai-providers/openai/test")
    assert prueba.status_code == 200
    cuerpo = prueba.json()
    assert cuerpo["last_test"]["success"] is True
    # Ni siquiera la respuesta de una prueba correcta lleva la clave.
    _sin_secretos(cuerpo, SECRETO_OPENAI)
