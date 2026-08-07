"""La creación de proyectos es alcanzable y valida como promete.

Regresión del 2026-08-07: `/projects/new` cuelga del mismo prefijo que
`/projects/{project_key}`, y el router de proyectos estaba registrado primero:
`GET /projects/new` caía en el detalle de proyecto y respondía "No existe el
proyecto solicitado". La lista de proyectos creados era inalcanzable desde el
panel. (La funcionalidad llegó de una tarea de la fábrica sin tests; estos son
los primeros.)
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _aislar_estado(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """El scaffold y el registro de creaciones, en tmp: nada toca /opt."""
    monkeypatch.setenv("AFA_NEW_PROJECT_SCAFFOLD_ROOT", str(tmp_path / "projects"))
    monkeypatch.setenv("AFA_PROJECT_CREATION_STATE_PATH", str(tmp_path / "creations"))


def test_la_lista_de_creaciones_no_cae_en_el_detalle_de_proyecto(
    admin_client: TestClient,
) -> None:
    """El router de creación va antes que el de proyectos: GET /projects/new es
    la lista de creaciones (200), no un proyecto llamado "new" (404)."""
    response = admin_client.get("/api/v1/projects/new")

    assert response.status_code == 200
    assert "projects" in response.json()


def test_la_configuracion_de_creacion_es_alcanzable(admin_client: TestClient) -> None:
    response = admin_client.get("/api/v1/projects/new/config")

    assert response.status_code == 200


def test_el_detalle_de_un_proyecto_del_catalogo_sigue_funcionando(
    admin_client: TestClient,
) -> None:
    """El reorden no rompe la ruta de siempre: los proyectos del catálogo
    real responden por su clave."""
    response = admin_client.get("/api/v1/projects/factory")

    assert response.status_code == 200
    assert response.json()["key"] == "factory"


def test_un_slug_con_guion_bajo_se_rechaza(admin_client: TestClient) -> None:
    """Regresión del intento real con `r_ed1`: 422 con el mensaje que explica
    el formato, no un error opaco."""
    response = admin_client.post(
        "/api/v1/projects/new",
        json={"slug": "r_ed1", "name": "Redes", "stack": "fastapi-nextjs"},
    )

    assert response.status_code == 422
    assert "minúsculas" in response.text
