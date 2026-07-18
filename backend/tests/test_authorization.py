"""Tests de autorización: qué puede hacer cada rol."""

from __future__ import annotations

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.api.v1.router import api_v1_router
from app.domain.entities.role import ROLE_PERMISSIONS, Permission, Role

PLAN = "/api/v1/orchestrator/plan"
PROJECTS = "/api/v1/projects"
STATUS = "/api/v1/status"

PETICION = {"description": "Añadir un endpoint de estado al backend de la plataforma"}


# --- POST /api/v1/orchestrator/plan ---------------------------------------


def test_viewer_no_puede_planificar(viewer_client: TestClient) -> None:
    response = viewer_client.post(PLAN, json=PETICION)

    assert response.status_code == 403


def test_operator_puede_planificar(operator_client: TestClient) -> None:
    response = operator_client.post(PLAN, json=PETICION)

    assert response.status_code == 200


def test_admin_puede_planificar(admin_client: TestClient) -> None:
    response = admin_client.post(PLAN, json=PETICION)

    assert response.status_code == 200


def test_sin_credenciales_es_401_no_403(anonymous_client: TestClient) -> None:
    """Sin identificar es 401; identificado y sin permiso, 403."""
    response = anonymous_client.post(PLAN, json=PETICION)

    assert response.status_code == 401


def test_el_403_no_revela_que_permiso_falta(viewer_client: TestClient) -> None:
    response = viewer_client.post(PLAN, json=PETICION)

    assert Permission.CREATE_PLAN.value not in response.text
    assert "operator" not in response.text
    assert "admin" not in response.text


# --- Lectura ---------------------------------------------------------------


@pytest.mark.parametrize("cliente", ["viewer_client", "operator_client", "admin_client"])
def test_todos_los_roles_pueden_leer_proyectos(
    cliente: str, request: pytest.FixtureRequest
) -> None:
    client: TestClient = request.getfixturevalue(cliente)

    assert client.get(PROJECTS).status_code == 200


@pytest.mark.parametrize("cliente", ["viewer_client", "operator_client", "admin_client"])
def test_todos_los_roles_pueden_ver_el_status(cliente: str, request: pytest.FixtureRequest) -> None:
    client: TestClient = request.getfixturevalue(cliente)

    assert client.get(STATUS).status_code == 200


def test_los_proyectos_no_son_publicos(anonymous_client: TestClient) -> None:
    """Exponen rutas del ERP y de telemetría: no deben leerse sin credencial."""
    assert anonymous_client.get(PROJECTS).status_code == 401


# --- Permisos del Project Manager -----------------------------------------

STATUS_FACTORY = "/api/v1/projects/factory/status"
COMMANDS_FACTORY = "/api/v1/projects/factory/commands"


def test_viewer_no_puede_ver_el_estado_del_repositorio(viewer_client: TestClient) -> None:
    assert viewer_client.get(STATUS_FACTORY).status_code == 403


def test_operator_puede_ver_el_estado_del_repositorio(operator_client: TestClient) -> None:
    assert operator_client.get(STATUS_FACTORY).status_code == 200


def test_admin_puede_ver_el_estado_del_repositorio(admin_client: TestClient) -> None:
    assert admin_client.get(STATUS_FACTORY).status_code == 200


def test_viewer_no_puede_ver_los_comandos(viewer_client: TestClient) -> None:
    assert viewer_client.get(COMMANDS_FACTORY).status_code == 403


def test_operator_no_puede_ver_los_comandos(operator_client: TestClient) -> None:
    """Los comandos revelan cómo se construye cada proyecto: solo admin."""
    assert operator_client.get(COMMANDS_FACTORY).status_code == 403


def test_admin_puede_ver_los_comandos(admin_client: TestClient) -> None:
    assert admin_client.get(COMMANDS_FACTORY).status_code == 200


@pytest.mark.parametrize("ruta", [STATUS_FACTORY, COMMANDS_FACTORY])
def test_sin_credenciales_los_endpoints_nuevos_devuelven_401(
    anonymous_client: TestClient, ruta: str
) -> None:
    assert anonymous_client.get(ruta).status_code == 401


# --- Tabla de permisos -----------------------------------------------------


def test_todo_rol_tiene_permisos_declarados() -> None:
    assert set(ROLE_PERMISSIONS) == set(Role)


def test_todo_permiso_esta_asignado_a_algun_rol() -> None:
    """Un permiso sin rol sería inalcanzable; uno olvidado, un agujero."""
    asignados = set().union(*ROLE_PERMISSIONS.values())

    assert asignados == set(Permission)


def test_la_escalada_de_permisos_es_creciente() -> None:
    """viewer ⊂ operator ⊂ admin: ningún rol pierde permisos al subir."""
    assert ROLE_PERMISSIONS[Role.VIEWER] < ROLE_PERMISSIONS[Role.OPERATOR]
    assert ROLE_PERMISSIONS[Role.OPERATOR] < ROLE_PERMISSIONS[Role.ADMIN]


def test_solo_admin_puede_leer_comandos() -> None:
    roles_con_permiso = {
        role
        for role, permisos in ROLE_PERMISSIONS.items()
        if Permission.READ_PROJECT_COMMANDS in permisos
    }

    assert roles_con_permiso == {Role.ADMIN}


def test_el_viewer_solo_tiene_lectura_de_proyectos() -> None:
    assert ROLE_PERMISSIONS[Role.VIEWER] == frozenset({Permission.READ_PROJECTS})


def test_viewer_no_tiene_permiso_de_planificacion() -> None:
    assert Permission.CREATE_PLAN not in ROLE_PERMISSIONS[Role.VIEWER]


def test_operator_y_admin_pueden_planificar() -> None:
    assert Permission.CREATE_PLAN in ROLE_PERMISSIONS[Role.OPERATOR]
    assert Permission.CREATE_PLAN in ROLE_PERMISSIONS[Role.ADMIN]


# --- Protegido por defecto -------------------------------------------------


def test_un_endpoint_nuevo_en_api_v1_nace_protegido(auth_env: None) -> None:
    """Sin declarar nada, un endpoint nuevo bajo /api/v1 debe exigir credencial.

    El router de prueba **hereda `dependencies` del router real** en vez de
    redeclararlas. Así el test sigue atado a la configuración de producción: si
    alguien retira la protección de `api_v1_router`, esta lista queda vacía y el
    endpoint responde 200, haciendo fallar el test.

    Aislado a propósito: `create_app()` devuelve una instancia nueva y el router
    extra es local, así que no se modifica ningún objeto compartido y el test es
    seguro bajo pytest-xdist.
    """
    from app.main import create_app

    extra = APIRouter(
        prefix=api_v1_router.prefix,
        dependencies=api_v1_router.dependencies,
    )

    @extra.get("/endpoint-de-prueba")
    def _endpoint_sin_anotaciones() -> dict[str, str]:
        return {"secreto": "no debería verse"}

    app = create_app()
    app.include_router(extra)

    with TestClient(app) as client:
        response = client.get("/api/v1/endpoint-de-prueba")

    assert response.status_code == 401
    assert "no debería verse" not in response.text


def test_el_router_de_api_v1_declara_la_proteccion(auth_env: None) -> None:
    """Complemento del test anterior: la protección está donde debe estar.

    Comprueba explícitamente que `api_v1_router` trae dependencias declaradas,
    para que el test de arriba no pueda pasar por herencia de una lista vacía.
    """
    from app.api.security import require_principal

    declaradas = [dependencia.dependency for dependencia in api_v1_router.dependencies]

    assert require_principal in declaradas


def test_todas_las_rutas_de_api_v1_exigen_autenticacion(anonymous_client: TestClient) -> None:
    """Barrido de todo /api/v1: ninguna ruta responde sin credencial.

    Se recorre el esquema OpenAPI en lugar de las dependencias declaradas, para
    comprobar el comportamiento real y no la intención del código.
    """
    esquema = anonymous_client.app.openapi()
    rutas = {
        path: metodos for path, metodos in esquema["paths"].items() if path.startswith("/api/v1")
    }
    assert rutas, "No se ha encontrado ninguna ruta bajo /api/v1."

    for path, metodos in rutas.items():
        for metodo in metodos:
            response = anonymous_client.request(metodo.upper(), path, json={})

            assert response.status_code == 401, (
                f"{metodo.upper()} {path} respondió {response.status_code} sin credencial."
            )
