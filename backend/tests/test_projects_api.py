"""Tests de los endpoints del catálogo de proyectos.

Independientes de la máquina: no se asume que los repositorios del catálogo
estén clonados. En CI las rutas de /opt/cmg-ai-factory no existen y
`exists=False` es la respuesta correcta, así que contra el catálogo real solo
se comprueba la forma de la respuesta. Lo que necesita un repositorio de verdad
usa uno temporal creado por el propio test.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata


def _con_ruta(project: ProjectMetadata, local_path: Path) -> ProjectMetadata:
    return dataclasses.replace(project, local_path=local_path)


PROJECTS = "/api/v1/projects"
RUTAS_INTERNAS = ("/opt/", "local_path", "workspace_path", "workspaces")


# --- Listado ---------------------------------------------------------------


def test_viewer_puede_listar_proyectos(viewer_client: TestClient) -> None:
    response = viewer_client.get(PROJECTS)

    assert response.status_code == 200
    keys = {p["key"] for p in response.json()["projects"]}
    assert keys == {k.value for k in ProjectKey}


def test_el_listado_incluye_capacidades_y_lenguajes(viewer_client: TestClient) -> None:
    proyectos = {p["key"]: p for p in viewer_client.get(PROJECTS).json()["projects"]}

    assert "read" in proyectos["factory"]["capabilities"]
    assert "python" in proyectos["erp"]["languages"]
    assert proyectos["telemetry"]["uses_docker"] is True


def test_el_erp_no_declara_run_tests(viewer_client: TestClient) -> None:
    """El repositorio del ERP no tiene pruebas: la API debe reflejarlo."""
    proyectos = {p["key"]: p for p in viewer_client.get(PROJECTS).json()["projects"]}

    assert "run_tests" not in proyectos["erp"]["capabilities"]
    assert "run_tests" in proyectos["factory"]["capabilities"]


# --- Detalle ---------------------------------------------------------------


def test_viewer_puede_ver_el_detalle(viewer_client: TestClient) -> None:
    response = viewer_client.get(f"{PROJECTS}/factory")

    assert response.status_code == 200
    detalle = response.json()
    assert detalle["default_branch"] == "main"
    assert detalle["toolchain"]["test_framework"] == "pytest"
    assert "test" in detalle["available_commands"]


def test_el_detalle_del_erp_muestra_el_toolchain_incompleto(viewer_client: TestClient) -> None:
    detalle = viewer_client.get(f"{PROJECTS}/erp").json()

    assert detalle["toolchain"]["test_framework"] is None
    assert detalle["toolchain"]["linter"] is None
    assert detalle["available_commands"] == ["compose_config"]


def test_el_detalle_incluye_agentes_preferidos(viewer_client: TestClient) -> None:
    detalle = viewer_client.get(f"{PROJECTS}/factory").json()

    roles = {a["role"] for a in detalle["preferred_agents"]}
    assert "developer" in roles
    assert all(a["provider"] and a["model"] for a in detalle["preferred_agents"])


# --- Semántica de proyecto inexistente ------------------------------------
#
# Una clave desconocida es un recurso que no existe (404), no un problema de
# forma de la petición (422). La conversión a ProjectKey ocurre en la capa de
# aplicación precisamente para que sea así.

CLAVES_DESCONOCIDAS = ["marketing", "produccion", "ERP", "erp-real", "factory2"]
ENDPOINTS_DE_PROYECTO = ["", "/status", "/commands"]


@pytest.mark.parametrize("clave", CLAVES_DESCONOCIDAS)
def test_clave_desconocida_devuelve_404(admin_client: TestClient, clave: str) -> None:
    response = admin_client.get(f"{PROJECTS}/{clave}")

    assert response.status_code == 404


@pytest.mark.parametrize("sufijo", ENDPOINTS_DE_PROYECTO)
def test_los_tres_endpoints_comparten_la_semantica_de_404(
    admin_client: TestClient, sufijo: str
) -> None:
    response = admin_client.get(f"{PROJECTS}/marketing{sufijo}")

    assert response.status_code == 404


@pytest.mark.parametrize("sufijo", ENDPOINTS_DE_PROYECTO)
def test_los_tres_endpoints_responden_200_con_una_clave_conocida(
    admin_client: TestClient, sufijo: str
) -> None:
    response = admin_client.get(f"{PROJECTS}/erp{sufijo}")

    assert response.status_code == 200


@pytest.mark.parametrize("sufijo", ENDPOINTS_DE_PROYECTO)
def test_el_404_no_filtra_rutas_ni_informacion_interna(
    admin_client: TestClient, sufijo: str
) -> None:
    response = admin_client.get(f"{PROJECTS}/marketing{sufijo}")

    texto = response.text
    assert "/opt/" not in texto
    assert "git@" not in texto
    assert "Traceback" not in texto
    # Tampoco se enumeran las claves válidas ni se refleja la entrada recibida.
    for clave in (k.value for k in ProjectKey):
        assert clave not in texto
    assert "marketing" not in texto


def test_el_404_de_clave_desconocida_es_indistinguible_del_de_clave_ausente(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sintácticamente inválida o ausente del catálogo: misma respuesta."""
    desconocida = admin_client.get(f"{PROJECTS}/marketing")

    catalogo = admin_client.app.state.project_catalog
    monkeypatch.setattr(catalogo, "get", lambda key: None)
    ausente = admin_client.get(f"{PROJECTS}/erp")

    assert desconocida.status_code == ausente.status_code == 404
    assert desconocida.json() == ausente.json()


def test_la_autenticacion_se_comprueba_antes_que_la_existencia(
    anonymous_client: TestClient,
) -> None:
    """Sin credencial, una clave inexistente no debe revelar que no existe."""
    assert anonymous_client.get(f"{PROJECTS}/marketing").status_code == 401


def test_los_permisos_se_comprueban_antes_que_la_existencia(
    viewer_client: TestClient,
) -> None:
    assert viewer_client.get(f"{PROJECTS}/marketing/commands").status_code == 403


def test_otras_validaciones_siguen_devolviendo_422(operator_client: TestClient) -> None:
    """Solo las claves de proyecto pasan a 404; el resto de 422 no cambia."""
    response = operator_client.post("/api/v1/orchestrator/plan", json={"description": ""})

    assert response.status_code == 422


# --- Ninguna respuesta expone rutas internas ------------------------------


@pytest.mark.parametrize("ruta", [PROJECTS, f"{PROJECTS}/factory", f"{PROJECTS}/erp"])
def test_las_respuestas_no_exponen_rutas_locales(viewer_client: TestClient, ruta: str) -> None:
    texto = viewer_client.get(ruta).text

    for fragmento in RUTAS_INTERNAS:
        assert fragmento not in texto


def test_las_respuestas_no_exponen_la_url_del_repositorio(viewer_client: TestClient) -> None:
    for ruta in (PROJECTS, f"{PROJECTS}/factory"):
        texto = viewer_client.get(ruta).text

        assert "git@" not in texto
        assert "repository" not in texto


def test_el_estado_no_expone_rutas_locales(operator_client: TestClient) -> None:
    texto = operator_client.get(f"{PROJECTS}/factory/status").text

    assert "/opt/" not in texto
    assert "git@" not in texto


# --- Estado del repositorio ------------------------------------------------
#
# Estos tests no pueden asumir que los repositorios del catálogo estén
# clonados: en CI las rutas de /opt/cmg-ai-factory no existen, y `exists=False`
# es entonces la respuesta correcta.
#
# Por eso, contra el catálogo real solo se comprueba la FORMA de la respuesta.
# El comportamiento sobre un repositorio sano se verifica aparte, con un
# repositorio Git temporal creado por el propio test.

CAMPOS_DE_ESTADO: dict[str, type | tuple[type, ...]] = {
    "exists": bool,
    "is_git_repository": bool,
    "default_branch": str,
    "current_branch": (str, type(None)),
    "is_on_default_branch": (bool, type(None)),
    "is_clean": (bool, type(None)),
    "ahead": (int, type(None)),
    "behind": (int, type(None)),
    "remote_matches_catalog": (bool, type(None)),
    "warnings": list,
}


@pytest.mark.parametrize("key", [k.value for k in ProjectKey])
def test_el_estado_tiene_la_forma_esperada(operator_client: TestClient, key: str) -> None:
    """Independiente de la máquina: no se afirma que el repositorio exista."""
    response = operator_client.get(f"{PROJECTS}/{key}/status")

    assert response.status_code == 200
    estado = response.json()
    assert set(estado) == set(CAMPOS_DE_ESTADO)
    for campo, tipo in CAMPOS_DE_ESTADO.items():
        assert isinstance(estado[campo], tipo), f"Campo '{campo}' con tipo inesperado."
    assert estado["default_branch"] == "main"


def test_un_repositorio_sano_se_refleja_en_el_estado(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    proyecto_en_repositorio_temporal: ProjectMetadata,
) -> None:
    """Camino completo sobre un repositorio Git creado por el test."""
    catalogo = operator_client.app.state.project_catalog
    monkeypatch.setattr(catalogo, "get", lambda key: proyecto_en_repositorio_temporal)

    response = operator_client.get(f"{PROJECTS}/erp/status")

    assert response.status_code == 200
    estado = response.json()
    assert estado["exists"] is True
    assert estado["is_git_repository"] is True
    assert estado["is_clean"] is True
    assert estado["current_branch"] == "main"
    assert estado["is_on_default_branch"] is True


def test_el_estado_de_una_ruta_inexistente_responde_200(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    proyecto_en_repositorio_temporal: ProjectMetadata,
) -> None:
    """Un proyecto sin clonar no es un error del servidor."""
    ausente = _con_ruta(
        proyecto_en_repositorio_temporal,
        proyecto_en_repositorio_temporal.local_path / "no-clonado",
    )
    monkeypatch.setattr(operator_client.app.state.project_catalog, "get", lambda key: ausente)

    response = operator_client.get(f"{PROJECTS}/erp/status")

    assert response.status_code == 200
    assert response.json()["exists"] is False
    assert response.json()["warnings"]


# --- Comandos --------------------------------------------------------------


def test_admin_puede_ver_los_comandos(admin_client: TestClient) -> None:
    response = admin_client.get(f"{PROJECTS}/factory/commands")

    assert response.status_code == 200
    cuerpo = response.json()
    comandos = {c["name"]: c for c in cuerpo["commands"]}
    assert comandos["test"]["argv"] == ["uv", "run", "pytest", "-q"]
    assert comandos["test"]["workdir"] == "backend"


def test_los_comandos_son_listas_de_argumentos_no_cadenas(admin_client: TestClient) -> None:
    for key in ProjectKey:
        cuerpo = admin_client.get(f"{PROJECTS}/{key.value}/commands").json()

        for comando in cuerpo["commands"]:
            assert isinstance(comando["argv"], list)
            assert all(isinstance(token, str) for token in comando["argv"])


def test_consultar_comandos_no_ejecuta_nada(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El endpoint devuelve datos: no debe lanzar ningún proceso."""
    import subprocess

    def _prohibido(*args: object, **kwargs: object) -> None:
        raise AssertionError("El endpoint de comandos no debe ejecutar procesos.")

    monkeypatch.setattr(subprocess, "run", _prohibido)
    monkeypatch.setattr(subprocess, "Popen", _prohibido)

    assert admin_client.get(f"{PROJECTS}/factory/commands").status_code == 200
