"""Fixtures compartidos.

No existe un cliente "por defecto": cada test declara con qué rol llama, o si
llama sin credenciales. Un cliente genérico de administrador haría pasar todos
los tests y ocultaría exactamente lo que hay que comprobar.

Las API keys se generan en tiempo de ejecución con `secrets.token_urlsafe`, así
que en el repositorio no queda ninguna clave literal.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.domain.entities.role import Role
from app.main import create_app


def new_api_key() -> str:
    """Clave aleatoria válida (43 caracteres, por encima del mínimo de 32)."""
    return secrets.token_urlsafe(32)


@pytest.fixture(scope="session")
def api_keys() -> dict[Role, str]:
    return {role: new_api_key() for role in Role}


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch, api_keys: dict[Role, str]) -> None:
    """Configura AFA_API_KEYS con una identidad por rol."""
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps(
            [
                {"principal_id": f"test-{role.value}", "role": role.value, "key": key}
                for role, key in api_keys.items()
            ]
        ),
    )


@pytest.fixture
def anonymous_client(auth_env: None) -> Iterator[TestClient]:
    """Cliente sin credenciales."""
    with TestClient(create_app()) as client:
        yield client


def _client_for(role: Role, api_keys: dict[Role, str]) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


@pytest.fixture
def viewer_client(auth_env: None, api_keys: dict[Role, str]) -> Iterator[TestClient]:
    yield from _client_for(Role.VIEWER, api_keys)


@pytest.fixture
def operator_client(auth_env: None, api_keys: dict[Role, str]) -> Iterator[TestClient]:
    yield from _client_for(Role.OPERATOR, api_keys)


@pytest.fixture
def admin_client(auth_env: None, api_keys: dict[Role, str]) -> Iterator[TestClient]:
    yield from _client_for(Role.ADMIN, api_keys)


@pytest.fixture
def raw_operator_client(auth_env: None, api_keys: dict[Role, str]) -> Iterator[TestClient]:
    """Operador con las excepciones del servidor sin relanzar.

    Necesario para observar la respuesta 500 que vería un cliente real en vez de
    que TestClient propague la excepción.
    """
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        client.headers["X-API-Key"] = api_keys[Role.OPERATOR]
        yield client
