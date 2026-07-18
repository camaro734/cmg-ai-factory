from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.exceptions import ConfigurationError
from app.infrastructure.config_files.yaml_project_repository import YamlProjectRepository


def test_lista_los_proyectos_del_yaml(viewer_client: TestClient) -> None:
    response = viewer_client.get("/api/v1/projects")

    assert response.status_code == 200
    projects = response.json()["projects"]
    keys = [p["key"] for p in projects]

    assert "erp" in keys
    assert "telemetry" in keys
    assert keys == sorted(keys)


def test_ningun_proyecto_declara_acceso_a_produccion(viewer_client: TestClient) -> None:
    projects = viewer_client.get("/api/v1/projects").json()["projects"]

    assert all(p["production_access"] is False for p in projects)


def test_yaml_sin_clave_projects_es_rechazado(tmp_path: Path) -> None:
    bad = tmp_path / "projects.yaml"
    bad.write_text("otra_cosa: {}", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        YamlProjectRepository(bad)


def test_proyecto_con_acceso_a_produccion_es_rechazado(tmp_path: Path) -> None:
    bad = tmp_path / "projects.yaml"
    bad.write_text(
        "projects:\n"
        "  erp:\n"
        "    repository: /tmp/erp\n"
        "    workspaces: /tmp/ws\n"
        "    production_access: true\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="producción"):
        YamlProjectRepository(bad)
