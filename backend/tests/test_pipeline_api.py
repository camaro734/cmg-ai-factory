"""API del Pipeline: permisos, códigos de estado y gating (ADR 0014).

El caso de uso y el registro se sustituyen por dobles: aquí se comprueba el
contrato HTTP (202 al lanzar, permisos, 404). La integración real —fases,
ejecutores, agentes de rol y registro en disco— está en `tests/test_pipeline.py`.

**Ningún test lanza nada:** el doble de `RunPipeline` devuelve un registro sin
ejecutar el pipeline.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_pipeline_registry, get_run_pipeline
from app.domain.entities.pipeline import PipelineRun, PipelineStatus
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.role import Role
from app.domain.ports.pipeline_registry import PipelineRegistry
from app.domain.services import pipeline_rules
from app.main import create_app

EJECUCION = "exec--pipeline--0123456789ab"
DESCRIPCION = "Añade una funcion de saludo al modulo de utilidades."
HUELLA = "a" * 64


def _running(execution_id: str = EJECUCION) -> PipelineRun:
    ahora = datetime.now(UTC)
    return PipelineRun(
        execution_id=execution_id,
        project_key=ProjectKey.ERP,
        branch="ai/task/x",
        status=PipelineStatus.RUNNING,
        phases=pipeline_rules.initial_phases(),
        started_at=ahora,
        updated_at=ahora,
        requested_by="test-admin",
    )


class RunPipelineFalso:
    def __init__(self) -> None:
        self.lanzamientos: list[str] = []
        self.aprobaciones_investigacion: list[str] = []
        self.ampliaciones: list[tuple[str, str]] = []
        self.saltos_investigacion: list[str] = []

    def start(self, *, execution_id: str, requested_by: str, **_: object) -> PipelineRun:
        self.lanzamientos.append(execution_id)
        return _running(execution_id)

    def approve_research(self, *, execution_id: str, **_: object) -> PipelineRun:
        self.aprobaciones_investigacion.append(execution_id)
        return _running(execution_id)

    def request_more_research(
        self, *, execution_id: str, feedback: str, **_: object
    ) -> PipelineRun:
        self.ampliaciones.append((execution_id, feedback))
        return _running(execution_id)

    def skip_research(self, *, execution_id: str, **_: object) -> PipelineRun:
        self.saltos_investigacion.append(execution_id)
        return _running(execution_id)


class RegistroPipelineFalso(PipelineRegistry):
    def __init__(self) -> None:
        self.registros: dict[str, PipelineRun] = {}

    def save_new(self, record: PipelineRun) -> None:
        self.registros[record.execution_id] = record

    def update(self, record: PipelineRun) -> None:
        self.registros[record.execution_id] = record

    def get(self, execution_id: str) -> PipelineRun | None:
        return self.registros.get(execution_id)

    def list_all(self) -> tuple[PipelineRun, ...]:
        return tuple(self.registros.values())


@pytest.fixture
def caso_de_uso() -> RunPipelineFalso:
    return RunPipelineFalso()


@pytest.fixture
def registro() -> RegistroPipelineFalso:
    return RegistroPipelineFalso()


def _cliente(
    role: Role,
    api_keys: dict[Role, str],
    caso_de_uso: RunPipelineFalso,
    registro: RegistroPipelineFalso,
) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_run_pipeline] = lambda: caso_de_uso
    app.dependency_overrides[get_pipeline_registry] = lambda: registro
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


@pytest.fixture
def admin(
    auth_env: None,
    api_keys: dict[Role, str],
    caso_de_uso: RunPipelineFalso,
    registro: RegistroPipelineFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.ADMIN, api_keys, caso_de_uso, registro)


@pytest.fixture
def operator(
    auth_env: None,
    api_keys: dict[Role, str],
    caso_de_uso: RunPipelineFalso,
    registro: RegistroPipelineFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.OPERATOR, api_keys, caso_de_uso, registro)


@pytest.fixture
def viewer(
    auth_env: None,
    api_keys: dict[Role, str],
    caso_de_uso: RunPipelineFalso,
    registro: RegistroPipelineFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.VIEWER, api_keys, caso_de_uso, registro)


def _cuerpo(**overrides: object) -> dict[str, object]:
    cuerpo: dict[str, object] = {
        "description": DESCRIPCION,
        "plan_fingerprint": HUELLA,
        "project_hint": "erp",
    }
    cuerpo.update(overrides)
    return cuerpo


# --- Lanzamiento ------------------------------------------------------------


def test_admin_lanza_el_pipeline_y_recibe_202(
    admin: TestClient, caso_de_uso: RunPipelineFalso
) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/pipeline", json=_cuerpo())

    assert respuesta.status_code == 202
    cuerpo = respuesta.json()
    assert cuerpo["status"] == "running"
    assert cuerpo["execution_id"] == EJECUCION
    # Todas las fases nacen pendientes.
    assert {f["status"] for f in cuerpo["phases"]} == {"pending"}
    assert caso_de_uso.lanzamientos == [EJECUCION]


def test_operator_no_puede_lanzar_el_pipeline(operator: TestClient) -> None:
    """Lanzar el pipeline modifica ficheros y abre un Pull Request: es de admin."""
    respuesta = operator.post(f"/api/v1/executions/{EJECUCION}/pipeline", json=_cuerpo())
    assert respuesta.status_code == 403


def test_viewer_no_puede_lanzar_el_pipeline(viewer: TestClient) -> None:
    respuesta = viewer.post(f"/api/v1/executions/{EJECUCION}/pipeline", json=_cuerpo())
    assert respuesta.status_code == 403


def test_un_cuerpo_incompleto_da_422(admin: TestClient) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/pipeline", json={"description": DESCRIPCION}
    )
    assert respuesta.status_code == 422


# --- Aprobación de la investigación (ADR 0020) -------------------------------


def test_admin_aprueba_la_investigacion_y_recibe_202(
    admin: TestClient, caso_de_uso: RunPipelineFalso
) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/pipeline/research/approve", json=_cuerpo()
    )

    assert respuesta.status_code == 202
    assert respuesta.json()["status"] == "running"
    assert caso_de_uso.aprobaciones_investigacion == [EJECUCION]


def test_admin_pide_mas_investigacion_con_su_feedback(
    admin: TestClient, caso_de_uso: RunPipelineFalso
) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/pipeline/research/changes",
        json=_cuerpo(feedback="Amplía las alternativas de librerías"),
    )

    assert respuesta.status_code == 202
    assert caso_de_uso.ampliaciones == [(EJECUCION, "Amplía las alternativas de librerías")]


def test_pedir_mas_sin_feedback_da_422(admin: TestClient) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/pipeline/research/changes", json=_cuerpo()
    )
    assert respuesta.status_code == 422


def test_admin_salta_la_investigacion(admin: TestClient, caso_de_uso: RunPipelineFalso) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/pipeline/research/skip", json=_cuerpo())

    assert respuesta.status_code == 202
    assert caso_de_uso.saltos_investigacion == [EJECUCION]


@pytest.mark.parametrize("accion", ["approve", "changes", "skip"])
def test_operator_no_puede_decidir_sobre_la_investigacion(
    operator: TestClient, accion: str
) -> None:
    respuesta = operator.post(
        f"/api/v1/executions/{EJECUCION}/pipeline/research/{accion}",
        json=_cuerpo(feedback="x"),
    )
    assert respuesta.status_code == 403


# --- Consulta ---------------------------------------------------------------


def test_consultar_un_pipeline_existente(
    admin: TestClient, operator: TestClient, registro: RegistroPipelineFalso
) -> None:
    registro.save_new(_running())

    respuesta = operator.get(f"/api/v1/executions/{EJECUCION}/pipeline")

    assert respuesta.status_code == 200
    assert respuesta.json()["execution_id"] == EJECUCION


def test_consultar_un_pipeline_inexistente_da_404(operator: TestClient) -> None:
    assert operator.get(f"/api/v1/executions/{EJECUCION}/pipeline").status_code == 404


def test_un_identificador_mal_formado_da_404(operator: TestClient) -> None:
    assert operator.get("/api/v1/executions/no-vale/pipeline").status_code == 404


def test_viewer_no_puede_consultar_el_pipeline(viewer: TestClient) -> None:
    assert viewer.get(f"/api/v1/executions/{EJECUCION}/pipeline").status_code == 403


def test_sin_credencial_no_se_llega_a_ninguna_parte(anonymous_client: TestClient) -> None:
    assert (
        anonymous_client.post(
            f"/api/v1/executions/{EJECUCION}/pipeline", json=_cuerpo()
        ).status_code
        == 401
    )
    assert anonymous_client.get(f"/api/v1/executions/{EJECUCION}/pipeline").status_code == 401


# --- Gating: pipeline no operativo ------------------------------------------


def test_sin_binario_ni_background_el_lanzamiento_responde_409(
    auth_env: None, api_keys: dict[Role, str]
) -> None:
    """Sin binario de Claude ni background activado, no hay pipeline que lanzar.

    Aquí NO se sustituye `get_run_pipeline`: se ejercita la dependencia real, que
    es la que decide si el pipeline puede operar. El mensaje no revela rutas.
    """
    app = create_app()
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[Role.ADMIN]
        respuesta = client.post(f"/api/v1/executions/{EJECUCION}/pipeline", json=_cuerpo())

    assert respuesta.status_code == 409
    assert "/opt/" not in respuesta.text
