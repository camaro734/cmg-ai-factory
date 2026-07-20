"""API de ejecuciones: permisos, códigos de estado y qué NO se expone.

Los adaptadores se sustituyen por dobles en memoria: aquí se comprueba el
contrato HTTP. La integración real —registro en disco y creación de worktrees—
está en tests/test_execution_engine.py, contra repositorios temporales.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.deps import (
    get_execution_registry,
    get_project_catalog,
    get_workspace_git,
    get_workspace_registry,
)
from app.application.use_cases.execution_commands import (
    HIGH_RISK_CONFIRMATION_PHRASE as FRASE_DE_APROBACION_REFORZADA,
)
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.execution import ExecutionId, ExecutionRecord
from app.domain.entities.execution_plan import PlanStepKind
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.role import Role
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.execution_registry import (
    ExecutionAlreadyExistsError,
    ExecutionRegistry,
)
from app.domain.services import execution_rules
from app.main import create_app
from tests.conftest import REPOSITORIO_DE_PRUEBA
from tests.test_workspaces_api import CatalogoFalso, GitFalso, RegistroFalso

RAIZ = Path("/opt/cmg-ai-factory")

TAREA_LOW = "Corregir un error en el formulario de facturas"
TAREA_HIGH = "Actualizar la documentacion del despliegue en produccion"
TAREA_BLOQUEADA = "Borrar la base de datos de produccion"

EJECUCION_INEXISTENTE = "exec--no-existe--0123456789ab"


class RegistroDeEjecucionesFalso(ExecutionRegistry):
    def __init__(self) -> None:
        self.registros: dict[str, ExecutionRecord] = {}

    def save_new(self, record: ExecutionRecord) -> None:
        if record.execution_id.value in self.registros:
            raise ExecutionAlreadyExistsError(record.execution_id.value)
        self.registros[record.execution_id.value] = record

    def update(self, record: ExecutionRecord) -> None:
        self.registros[record.execution_id.value] = record

    def get(self, execution_id: ExecutionId) -> ExecutionRecord | None:
        return self.registros.get(execution_id.value)

    def list_all(self) -> tuple[ExecutionRecord, ...]:
        return tuple(self.registros.values())


@pytest.fixture
def proyecto() -> ProjectMetadata:
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="ERP de prueba",
        local_path=RAIZ / "projects" / "erp",
        workspace_path=RAIZ / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        capabilities=ProjectCapabilities(frozenset({Capability.READ, Capability.CREATE_WORKSPACE})),
    )


@pytest.fixture
def registro_ejecuciones() -> RegistroDeEjecucionesFalso:
    return RegistroDeEjecucionesFalso()


@pytest.fixture
def git_falso() -> GitFalso:
    return GitFalso()


@pytest.fixture
def registro_workspaces() -> RegistroFalso:
    return RegistroFalso()


def _cliente(
    role: Role,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    git_falso: GitFalso,
    registro_workspaces: RegistroFalso,
) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_project_catalog] = lambda: CatalogoFalso(proyecto)
    app.dependency_overrides[get_execution_registry] = lambda: registro_ejecuciones
    app.dependency_overrides[get_workspace_git] = lambda: git_falso
    app.dependency_overrides[get_workspace_registry] = lambda: registro_workspaces
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


@pytest.fixture
def admin(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    git_falso: GitFalso,
    registro_workspaces: RegistroFalso,
) -> Iterator[TestClient]:
    yield from _cliente(
        Role.ADMIN, api_keys, proyecto, registro_ejecuciones, git_falso, registro_workspaces
    )


@pytest.fixture
def operator(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    git_falso: GitFalso,
    registro_workspaces: RegistroFalso,
) -> Iterator[TestClient]:
    yield from _cliente(
        Role.OPERATOR, api_keys, proyecto, registro_ejecuciones, git_falso, registro_workspaces
    )


@pytest.fixture
def viewer(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    git_falso: GitFalso,
    registro_workspaces: RegistroFalso,
) -> Iterator[TestClient]:
    yield from _cliente(
        Role.VIEWER, api_keys, proyecto, registro_ejecuciones, git_falso, registro_workspaces
    )


def huella(proyecto: ProjectMetadata, work_request_id: str, description: str) -> str:
    plan = PlanWorkRequest(CatalogoFalso(proyecto)).execute(
        WorkRequest(id=work_request_id, description=description, project_hint=ProjectKey.ERP)
    )
    return execution_rules.plan_fingerprint(plan)


def cuerpo(
    proyecto: ProjectMetadata,
    work_request_id: str = "req-1",
    description: str = TAREA_LOW,
) -> dict[str, str]:
    return {
        "work_request_id": work_request_id,
        "description": description,
        "project_hint": ProjectKey.ERP.value,
        "plan_fingerprint": huella(proyecto, work_request_id, description),
    }


# --- Permisos ---------------------------------------------------------------


def test_viewer_no_puede_consultar_ejecuciones(viewer: TestClient) -> None:
    assert viewer.get("/api/v1/executions").status_code == 403


def test_viewer_no_puede_crear_ejecuciones(viewer: TestClient, proyecto: ProjectMetadata) -> None:
    assert viewer.post("/api/v1/executions", json=cuerpo(proyecto)).status_code == 403


def test_operator_puede_consultar(operator: TestClient) -> None:
    assert operator.get("/api/v1/executions").status_code == 200


def test_operator_no_puede_crear(operator: TestClient, proyecto: ProjectMetadata) -> None:
    assert operator.post("/api/v1/executions", json=cuerpo(proyecto)).status_code == 403


@pytest.mark.parametrize("accion", ["approve", "prepare", "cancel"])
def test_operator_no_puede_aprobar_preparar_ni_cancelar(operator: TestClient, accion: str) -> None:
    respuesta = operator.post(f"/api/v1/executions/{EJECUCION_INEXISTENTE}/{accion}")

    # 403 antes que 404: el permiso se comprueba antes de mirar si existe, así
    # que un rol sin permiso no puede sondear qué ejecuciones hay.
    assert respuesta.status_code == 403


def test_sin_credencial_es_401(anonymous_client: TestClient) -> None:
    assert anonymous_client.get("/api/v1/executions").status_code == 401


# --- Creación ---------------------------------------------------------------


def test_admin_crea_una_ejecucion_lista(admin: TestClient, proyecto: ProjectMetadata) -> None:
    respuesta = admin.post("/api/v1/executions", json=cuerpo(proyecto))

    assert respuesta.status_code == 201
    datos = respuesta.json()
    assert datos["status"] == "ready"
    assert datos["risk"] == "low"
    assert datos["workspace_id"] is None
    assert datos["created_by"] == "test-admin"


def test_una_tarea_de_riesgo_alto_queda_pendiente_de_aprobacion(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    respuesta = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=TAREA_HIGH))

    datos = respuesta.json()
    assert datos["status"] == "pending_approval"
    assert datos["requires_human_approval"] is True
    assert any("aprobación" in aviso for aviso in datos["warnings"])


def test_un_plan_bloqueado_devuelve_409(
    admin: TestClient,
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
) -> None:
    respuesta = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=TAREA_BLOQUEADA))

    assert respuesta.status_code == 409
    assert "desbloquearlo" in respuesta.json()["detail"]
    assert registro_ejecuciones.registros == {}


def test_una_huella_falsa_devuelve_409_sin_crear_nada(
    admin: TestClient,
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
) -> None:
    peticion = cuerpo(proyecto)
    peticion["plan_fingerprint"] = "b" * 64

    respuesta = admin.post("/api/v1/executions", json=peticion)

    assert respuesta.status_code == 409
    assert registro_ejecuciones.registros == {}


def test_el_cliente_no_puede_imponer_riesgo_ni_pasos(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    """Campos extra en el cuerpo: se ignoran, no se aceptan."""
    peticion = cuerpo(proyecto, description=TAREA_HIGH)
    peticion.update(
        {
            "risk": "low",
            "requires_human_approval": False,
            "steps": [],
            "status": "prepared",
        }
    )

    datos = admin.post("/api/v1/executions", json=peticion).json()

    assert datos["risk"] == "high"
    assert datos["requires_human_approval"] is True
    assert datos["status"] == "pending_approval"


def test_no_se_puede_suplantar_la_autoria(admin: TestClient, proyecto: ProjectMetadata) -> None:
    peticion = cuerpo(proyecto)
    peticion["created_by"] = "otra-persona"

    datos = admin.post("/api/v1/executions", json=peticion).json()

    assert datos["created_by"] == "test-admin"


def test_duplicar_una_ejecucion_devuelve_409(admin: TestClient, proyecto: ProjectMetadata) -> None:
    admin.post("/api/v1/executions", json=cuerpo(proyecto))

    respuesta = admin.post("/api/v1/executions", json=cuerpo(proyecto))

    assert respuesta.status_code == 409


def test_una_descripcion_vacia_es_422(admin: TestClient, proyecto: ProjectMetadata) -> None:
    peticion = cuerpo(proyecto)
    peticion["description"] = "   "

    assert admin.post("/api/v1/executions", json=peticion).status_code == 422


def test_una_huella_de_longitud_invalida_es_422(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    peticion = cuerpo(proyecto)
    peticion["plan_fingerprint"] = "corta"

    assert admin.post("/api/v1/executions", json=peticion).status_code == 422


# --- Ciclo de vida ----------------------------------------------------------


def test_ciclo_completo_aprobar_preparar(admin: TestClient, proyecto: ProjectMetadata) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=TAREA_HIGH)).json()
    identificador = creada["execution_id"]

    aprobada = admin.post(
        f"/api/v1/executions/{identificador}/approve",
        json={"confirmed": True, "confirmation_phrase": FRASE_DE_APROBACION_REFORZADA},
    )
    assert aprobada.status_code == 200
    assert aprobada.json()["status"] == "ready"
    assert aprobada.json()["approved_by"] == "test-admin"

    preparada = admin.post(f"/api/v1/executions/{identificador}/prepare")
    assert preparada.status_code == 200
    assert preparada.json()["status"] == "prepared"
    assert preparada.json()["workspace_id"] is not None


def test_aprobar_riesgo_alto_sin_cuerpo_es_409_no_422(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    """Sin `confirmed` ni `confirmation_phrase`: rechazado, pero no por el body."""
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=TAREA_HIGH)).json()

    respuesta = admin.post(f"/api/v1/executions/{creada['execution_id']}/approve")

    assert respuesta.status_code == 409


def test_aprobar_riesgo_alto_con_frase_incorrecta_es_409(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=TAREA_HIGH)).json()

    respuesta = admin.post(
        f"/api/v1/executions/{creada['execution_id']}/approve",
        json={"confirmed": True, "confirmation_phrase": "lo apruebo"},
    )

    assert respuesta.status_code == 409


def test_aprobar_una_ejecucion_inexistente_sin_cuerpo_es_404(admin: TestClient) -> None:
    """El cuerpo opcional no debe adelantarse a la comprobación de existencia."""
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION_INEXISTENTE}/approve")

    assert respuesta.status_code == 404


def test_preparar_sin_aprobar_devuelve_409(
    admin: TestClient, proyecto: ProjectMetadata, git_falso: GitFalso
) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=TAREA_HIGH)).json()

    respuesta = admin.post(f"/api/v1/executions/{creada['execution_id']}/prepare")

    assert respuesta.status_code == 409
    # Y no se ha creado ningún worktree.
    assert len(git_falso.worktrees) == 1


def test_cancelar_antes_de_preparar_no_crea_worktree(
    admin: TestClient, proyecto: ProjectMetadata, git_falso: GitFalso
) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto)).json()

    respuesta = admin.post(f"/api/v1/executions/{creada['execution_id']}/cancel")

    assert respuesta.status_code == 200
    assert respuesta.json()["status"] == "cancelled"
    assert respuesta.json()["workspace_id"] is None
    assert len(git_falso.worktrees) == 1


def test_cancelar_una_preparada_conserva_el_workspace(
    admin: TestClient, proyecto: ProjectMetadata, git_falso: GitFalso
) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto)).json()
    identificador = creada["execution_id"]
    admin.post(f"/api/v1/executions/{identificador}/prepare")

    cancelada = admin.post(f"/api/v1/executions/{identificador}/cancel").json()

    assert cancelada["status"] == "cancelled"
    assert cancelada["workspace_id"] is not None
    assert any("se conservan" in aviso for aviso in cancelada["warnings"])
    # El worktree sigue ahí: cancelar no borra nada.
    assert git_falso.eliminados == []
    assert len(git_falso.worktrees) == 2


def test_acciones_sobre_una_ejecucion_inexistente_son_404(admin: TestClient) -> None:
    for accion in ("approve", "prepare", "cancel"):
        respuesta = admin.post(f"/api/v1/executions/{EJECUCION_INEXISTENTE}/{accion}")
        assert respuesta.status_code == 404


def test_un_identificador_con_travesia_es_404(admin: TestClient) -> None:
    assert admin.get("/api/v1/executions/..%2F..%2Fetc%2Fpasswd").status_code == 404


def test_consultar_y_listar(admin: TestClient, proyecto: ProjectMetadata) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto)).json()

    detalle = admin.get(f"/api/v1/executions/{creada['execution_id']}")
    listado = admin.get("/api/v1/executions")

    assert detalle.status_code == 200
    assert detalle.json()["execution_id"] == creada["execution_id"]
    assert len(listado.json()["executions"]) == 1


# --- Qué NO se expone -------------------------------------------------------


def test_la_respuesta_no_expone_rutas_ni_la_descripcion(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto)).json()
    identificador = creada["execution_id"]
    admin.post(f"/api/v1/executions/{identificador}/prepare")

    for cuerpo_respuesta in (
        admin.get(f"/api/v1/executions/{identificador}").text,
        admin.get("/api/v1/executions").text,
    ):
        assert "/opt/" not in cuerpo_respuesta
        assert "local_path" not in cuerpo_respuesta
        assert "workspace_path" not in cuerpo_respuesta
        assert "formulario de facturas" not in cuerpo_respuesta
        assert REPOSITORIO_DE_PRUEBA not in cuerpo_respuesta


def test_la_respuesta_expone_las_fases_pero_no_su_texto(
    admin: TestClient, proyecto: ProjectMetadata
) -> None:
    """Se puede saber qué fases tiene la ejecución, no qué se escribió al pedirla."""
    datos = admin.post("/api/v1/executions", json=cuerpo(proyecto)).json()

    assert datos["step_count"] == len(datos["steps"])
    assert datos["steps"]
    for fase in datos["steps"]:
        assert set(fase) == {"order", "kind"}
        assert fase["kind"] in {k.value for k in PlanStepKind}
    assert [f["order"] for f in datos["steps"]] == list(range(1, len(datos["steps"]) + 1))


@pytest.mark.parametrize(
    "descripcion",
    [
        "Corregir el fichero /opt/cmg-ai-factory/projects/erp/app.py",
        "Usar la clave AKIAIOSFODNN7EXAMPLE en el formulario",
        "Arreglar <script>alert(1)</script> en facturas",
        "Tocar el servidor Dell y la contraseña admin123",
    ],
)
def test_ninguna_descripcion_llega_a_la_respuesta_de_la_api(
    admin: TestClient, proyecto: ProjectMetadata, descripcion: str
) -> None:
    """Rutas, secretos y texto libre no salen por ninguno de los tres endpoints."""
    creada = admin.post("/api/v1/executions", json=cuerpo(proyecto, description=descripcion)).json()
    identificador = creada["execution_id"]

    respuestas = (
        admin.post(f"/api/v1/executions/{identificador}/cancel").text,
        admin.get(f"/api/v1/executions/{identificador}").text,
        admin.get("/api/v1/executions").text,
    )

    for texto in respuestas:
        for palabra in descripcion.split():
            if len(palabra) > 4:
                assert palabra not in texto, f"'{palabra}' se ha filtrado en la respuesta"
