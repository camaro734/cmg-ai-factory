"""Fixtures compartidos.

No existe un cliente "por defecto": cada test declara con qué rol llama, o si
llama sin credenciales. Un cliente genérico de administrador haría pasar todos
los tests y ocultaría exactamente lo que hay que comprobar.

Las API keys se generan en tiempo de ejecución con `secrets.token_urlsafe`, así
que en el repositorio no queda ninguna clave literal.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.project_capabilities import ProjectCapabilities
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.role import Role
from app.main import create_app

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}

REPOSITORIO_DE_PRUEBA = "git@github-test:owner/repo.git"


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


# --- Repositorios Git temporales -------------------------------------------
#
# Ningún test debe depender de que los repositorios del catálogo estén clonados
# en la máquina: en CI las rutas de /opt/cmg-ai-factory no existen. Cuando un
# test necesita un repositorio de verdad, se lo crea.


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        env={**os.environ, **GIT_IDENTITY},
    )


@pytest.fixture
def repositorio_temporal(tmp_path: Path) -> Path:
    """Repositorio Git limpio, en 'main', con 'origin' y su rama remota local.

    La referencia refs/remotes/origin/main se crea en disco sin red: es lo que
    dejaría un fetch previo, y permite calcular ahead/behind.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("contenido\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "inicial")
    git(repo, "remote", "add", "origin", REPOSITORIO_DE_PRUEBA)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


@pytest.fixture
def proyecto_en_repositorio_temporal(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    """ProjectMetadata real apuntando al repositorio temporal.

    Se reubica ALLOWED_ROOT en tmp_path para poder construir la entidad de
    verdad, en lugar de un doble que no ejercitaría sus invariantes.
    """
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto de prueba",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspace",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        capabilities=ProjectCapabilities(frozenset()),
    )


@pytest.fixture
def raw_operator_client(auth_env: None, api_keys: dict[Role, str]) -> Iterator[TestClient]:
    """Operador con las excepciones del servidor sin relanzar.

    Necesario para observar la respuesta 500 que vería un cliente real en vez de
    que TestClient propague la excepción.
    """
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        client.headers["X-API-Key"] = api_keys[Role.OPERATOR]
        yield client
