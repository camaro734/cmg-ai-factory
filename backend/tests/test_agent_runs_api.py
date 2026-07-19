"""API del Claude Code Adapter: permisos, códigos de estado y qué NO se expone.

Los adaptadores se sustituyen por dobles en memoria: aquí se comprueba el
contrato HTTP. La integración real —procesos, worktrees, bloqueos y registro en
disco— está en `tests/test_claude_adapter.py`.

**El ejecutor falso no lanza nada.** Ningún test de este fichero arranca Claude
Code ni consume API.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.deps import (
    get_agent_run_registry,
    get_run_claude_agent,
)
from app.application.use_cases.agent_run_commands import RunClaudeAgent
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.agent import AgentRole
from app.domain.entities.agent_run import (
    AgentRunId,
    AgentRunRecord,
    AgentRunStatus,
    WorkspaceChanges,
)
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.command_run import CommandOutput
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import PreferredAgent, ProjectMetadata
from app.domain.entities.role import Role
from app.domain.entities.work_request import WorkRequest
from app.domain.entities.workspace import (
    WorkspaceId,
    WorkspaceRecord,
    WorktreeEntry,
)
from app.domain.ports.agent_executor import AgentExecutor, AgentInvocation, RawAgentResult
from app.domain.ports.agent_run_registry import (
    AgentRunAlreadyExistsError,
    AgentRunRegistry,
)
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError
from app.domain.ports.workspace_change_inspector import WorkspaceChangeInspector
from app.domain.services import execution_rules
from app.main import create_app
from tests.conftest import REPOSITORIO_DE_PRUEBA
from tests.test_executions_api import RegistroDeEjecucionesFalso
from tests.test_workspaces_api import CatalogoFalso, GitFalso, RegistroFalso

RAIZ = Path("/opt/cmg-ai-factory")
RAMA = "ai/task/agente"
EJECUCION = "exec--agente--0123456789ab"
WORKSPACE = "erp--task-agente--0123456789ab"
PETICION_TRABAJO = "peticion-agente"
DESCRIPCION = "Añade una funcion de saludo al modulo de utilidades."
MODELO = "claude-sonnet-5"

AGENT_RUN_INEXISTENTE = "arun--claude--0123456789ab"


# --- Dobles -----------------------------------------------------------------


class EjecutorFalso(AgentExecutor):
    """No lanza procesos. Registra qué se le pidió ejecutar."""

    def __init__(self) -> None:
        self.invocaciones: list[AgentInvocation] = []
        self.resultado = RawAgentResult(
            exit_code=0,
            timed_out=False,
            stdout="tarea completada",
            stderr="",
            duration_ms=12,
        )

    def run(self, invocation: AgentInvocation) -> RawAgentResult:
        self.invocaciones.append(invocation)
        return self.resultado


class RegistroDeAgentesFalso(AgentRunRegistry):
    def __init__(self) -> None:
        self.registros: dict[str, AgentRunRecord] = {}

    def save_new(self, record: AgentRunRecord) -> None:
        if record.agent_run_id.value in self.registros:
            raise AgentRunAlreadyExistsError(record.agent_run_id.value)
        self.registros[record.agent_run_id.value] = record

    def update(self, record: AgentRunRecord) -> None:
        self.registros[record.agent_run_id.value] = record

    def get(self, agent_run_id: AgentRunId) -> AgentRunRecord | None:
        return self.registros.get(agent_run_id.value)

    def list_all(self) -> tuple[AgentRunRecord, ...]:
        return tuple(self.registros.values())


class BloqueoFalso(CommandLock):
    def __init__(self) -> None:
        self.tomados: set[str] = set()
        self.ocupado = False

    @contextmanager
    def hold(self, key: str) -> Iterator[None]:
        if self.ocupado:
            raise LockNotAvailableError(key)
        self.tomados.add(key)
        try:
            yield
        finally:
            self.tomados.discard(key)


class InspectorFalso(WorkspaceChangeInspector):
    def __init__(self) -> None:
        self.resultado: WorkspaceChanges | None = WorkspaceChanges(
            files_modified=1, lines_added=3, lines_removed=1, paths=("README.md",)
        )

    def changes_in(self, workspace_path: Path) -> WorkspaceChanges | None:
        return self.resultado


# --- Fixtures ---------------------------------------------------------------


@pytest.fixture
def proyecto() -> ProjectMetadata:
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="ERP de prueba",
        local_path=RAIZ / "projects" / "erp",
        workspace_path=RAIZ / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        capabilities=ProjectCapabilities(
            frozenset({Capability.READ, Capability.CREATE_WORKSPACE, Capability.MODIFY_CODE})
        ),
        preferred_agents=tuple(
            PreferredAgent(role=rol, provider="anthropic", model=MODELO) for rol in AgentRole
        ),
    )


@pytest.fixture
def planificador(proyecto: ProjectMetadata) -> PlanWorkRequest:
    return PlanWorkRequest(CatalogoFalso(proyecto))


@pytest.fixture
def huella(planificador: PlanWorkRequest) -> str:
    """Huella del plan que el servidor recalculará con esta misma descripción."""
    plan = planificador.execute(
        WorkRequest(id=PETICION_TRABAJO, description=DESCRIPCION, project_hint=ProjectKey.ERP)
    )
    return execution_rules.plan_fingerprint(plan)


@pytest.fixture
def registro_ejecuciones(huella: str) -> RegistroDeEjecucionesFalso:
    registro = RegistroDeEjecucionesFalso()
    ahora = datetime.now(UTC)
    registro.save_new(
        ExecutionRecord(
            execution_id=ExecutionId(EJECUCION),
            work_request_id=PETICION_TRABAJO,
            project_key=ProjectKey.ERP,
            agent=AgentRole.DEVELOPER,
            risk=RiskLevel.LOW,
            requires_human_approval=False,
            steps=(ExecutionStep(order=1, kind=PlanStepKind.IMPLEMENT_CHANGE),),
            step_count=1,
            plan_fingerprint=huella,
            description_digest=execution_rules.description_digest(DESCRIPCION),
            branch=AiBranch(RAMA),
            status=ExecutionStatus.PREPARED,
            created_at=ahora,
            created_by="test-admin",
            updated_at=ahora,
            workspace_id=WorkspaceId(WORKSPACE),
        )
    )
    return registro


@pytest.fixture
def registro_workspaces() -> RegistroFalso:
    registro = RegistroFalso()
    registro.save(
        WorkspaceRecord(
            workspace_id=WorkspaceId(WORKSPACE),
            project_key=ProjectKey.ERP,
            branch=AiBranch(RAMA),
            base_branch="main",
            path=RAIZ / "workspaces" / "erp" / WORKSPACE,
            created_at=datetime.now(UTC),
            created_by="test-admin",
        )
    )
    return registro


@pytest.fixture
def git_falso() -> GitFalso:
    git = GitFalso()
    git.worktrees.append(
        WorktreeEntry(path=RAIZ / "workspaces" / "erp" / WORKSPACE, branch=RAMA, is_main=False)
    )
    return git


@pytest.fixture
def ejecutor() -> EjecutorFalso:
    return EjecutorFalso()


@pytest.fixture
def registro_agentes() -> RegistroDeAgentesFalso:
    return RegistroDeAgentesFalso()


@pytest.fixture
def bloqueo() -> BloqueoFalso:
    return BloqueoFalso()


@pytest.fixture
def inspector() -> InspectorFalso:
    return InspectorFalso()


@pytest.fixture
def caso_de_uso(
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    registro_workspaces: RegistroFalso,
    git_falso: GitFalso,
    registro_agentes: RegistroDeAgentesFalso,
    ejecutor: EjecutorFalso,
    bloqueo: BloqueoFalso,
    planificador: PlanWorkRequest,
    inspector: InspectorFalso,
) -> RunClaudeAgent:
    return RunClaudeAgent(
        CatalogoFalso(proyecto),
        registro_ejecuciones,
        registro_workspaces,
        git_falso,
        registro_agentes,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path="/usr/bin/true",
        timeout_seconds=900,
        max_budget_usd=5.0,
    )


def _cliente(
    role: Role,
    api_keys: dict[Role, str],
    caso_de_uso: RunClaudeAgent,
    registro_agentes: RegistroDeAgentesFalso,
) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_run_claude_agent] = lambda: caso_de_uso
    app.dependency_overrides[get_agent_run_registry] = lambda: registro_agentes
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


@pytest.fixture
def admin(
    auth_env: None,
    api_keys: dict[Role, str],
    caso_de_uso: RunClaudeAgent,
    registro_agentes: RegistroDeAgentesFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.ADMIN, api_keys, caso_de_uso, registro_agentes)


@pytest.fixture
def operator(
    auth_env: None,
    api_keys: dict[Role, str],
    caso_de_uso: RunClaudeAgent,
    registro_agentes: RegistroDeAgentesFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.OPERATOR, api_keys, caso_de_uso, registro_agentes)


@pytest.fixture
def viewer(
    auth_env: None,
    api_keys: dict[Role, str],
    caso_de_uso: RunClaudeAgent,
    registro_agentes: RegistroDeAgentesFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.VIEWER, api_keys, caso_de_uso, registro_agentes)


def _cuerpo(huella: str, **overrides: object) -> dict[str, object]:
    cuerpo: dict[str, object] = {
        "agent_run_request_id": "peticion-1",
        "description": DESCRIPCION,
        "plan_fingerprint": huella,
        "project_hint": "erp",
    }
    cuerpo.update(overrides)
    return cuerpo


# --- Camino feliz -----------------------------------------------------------


def test_admin_puede_lanzar_el_agente(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))

    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert cuerpo["status"] == "succeeded"
    assert cuerpo["model"] == MODELO
    assert cuerpo["agent_run_id"].startswith("arun--claude--")
    assert cuerpo["requested_by"] == "test-admin"


def test_el_resumen_de_cambios_sale_en_la_respuesta(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))

    cambios = respuesta.json()["changes"]
    assert cambios["files_modified"] == 1
    assert cambios["lines_added"] == 3
    assert cambios["paths"] == ["README.md"]


# --- Permisos ----------------------------------------------------------------


def test_operator_no_puede_lanzar_el_agente(operator: TestClient, huella: str) -> None:
    """Lanzar un agente modifica ficheros del proyecto."""
    respuesta = operator.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))
    assert respuesta.status_code == 403


def test_viewer_no_puede_lanzar_el_agente(viewer: TestClient, huella: str) -> None:
    respuesta = viewer.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))
    assert respuesta.status_code == 403


def test_operator_puede_consultar_resultados(
    operator: TestClient, admin: TestClient, huella: str
) -> None:
    """Leer no ejecuta nada: por eso son dos permisos distintos."""
    admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))

    assert operator.get("/api/v1/agent-runs").status_code == 200


def test_viewer_no_puede_consultar_resultados(viewer: TestClient) -> None:
    assert viewer.get("/api/v1/agent-runs").status_code == 403


def test_sin_credencial_no_se_llega_a_ninguna_parte(
    anonymous_client: TestClient, huella: str
) -> None:
    assert anonymous_client.get("/api/v1/agent-runs").status_code == 401
    assert (
        anonymous_client.post(
            f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella)
        ).status_code
        == 401
    )


def test_el_permiso_se_comprueba_antes_de_mirar_si_la_ejecucion_existe(
    viewer: TestClient, huella: str
) -> None:
    """Un rol sin permiso no puede sondear qué ejecuciones hay."""
    respuesta = viewer.post(
        "/api/v1/executions/exec--no-existe--0123456789ab/agents/claude",
        json=_cuerpo(huella),
    )
    assert respuesta.status_code == 403


# --- Errores -----------------------------------------------------------------


def test_una_ejecucion_inexistente_da_404(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(
        "/api/v1/executions/exec--no-existe--0123456789ab/agents/claude",
        json=_cuerpo(huella),
    )
    assert respuesta.status_code == 404


def test_una_descripcion_distinta_da_409(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/agents/claude",
        json=_cuerpo(huella, description="Borra la base de datos de produccion."),
    )
    assert respuesta.status_code == 409


def test_una_huella_distinta_da_409(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/agents/claude",
        json=_cuerpo(huella, plan_fingerprint="0" * 64),
    )
    assert respuesta.status_code == 409


def test_repetir_el_identificador_de_peticion_da_409(admin: TestClient, huella: str) -> None:
    admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))
    assert respuesta.status_code == 409


def test_si_hay_otro_agente_en_curso_da_409(
    admin: TestClient, huella: str, bloqueo: BloqueoFalso
) -> None:
    bloqueo.ocupado = True
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))
    assert respuesta.status_code == 409


@pytest.mark.parametrize(
    "invalido",
    [
        {"description": DESCRIPCION, "plan_fingerprint": "x"},
        {"agent_run_request_id": "x", "plan_fingerprint": "x"},
        {"agent_run_request_id": "x", "description": DESCRIPCION},
        {"agent_run_request_id": "", "description": DESCRIPCION, "plan_fingerprint": "x"},
    ],
)
def test_un_cuerpo_incompleto_da_422(admin: TestClient, invalido: dict[str, str]) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=invalido)
    assert respuesta.status_code == 422


def test_una_descripcion_demasiado_larga_da_422(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/agents/claude",
        json=_cuerpo(huella, description="a" * 8_001),
    )
    assert respuesta.status_code == 422


def test_una_ejecucion_de_agente_inexistente_da_404(operator: TestClient) -> None:
    assert operator.get(f"/api/v1/agent-runs/{AGENT_RUN_INEXISTENTE}").status_code == 404


def test_un_identificador_mal_formado_da_404(operator: TestClient) -> None:
    """Mal formado e inexistente son el mismo caso para quien llama."""
    assert operator.get("/api/v1/agent-runs/no-vale").status_code == 404


# --- Qué NO se expone --------------------------------------------------------


def test_la_respuesta_no_expone_la_descripcion_ni_el_prompt(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))

    crudo = respuesta.text
    assert DESCRIPCION not in crudo
    assert "REGLAS QUE NO PUEDES SALTARTE" not in crudo
    # Pero sí lo que permite correlacionar.
    assert respuesta.json()["prompt_digest"]
    assert respuesta.json()["prompt_chars"] > 0


def test_la_respuesta_no_expone_rutas_ni_el_argv(admin: TestClient, huella: str) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))

    crudo = respuesta.text
    assert "/opt/cmg-ai-factory" not in crudo
    assert "--print" not in crudo
    assert "--tools" not in crudo

    cuerpo = respuesta.json()
    for campo in ("argv", "cwd", "env", "path", "prompt", "description", "diff"):
        assert campo not in cuerpo


def test_el_listado_no_expone_rutas(admin: TestClient, operator: TestClient, huella: str) -> None:
    admin.post(f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella))

    respuesta = operator.get("/api/v1/agent-runs")
    assert respuesta.status_code == 200
    assert "/opt/cmg-ai-factory" not in respuesta.text


def test_se_puede_consultar_una_ejecucion_concreta(
    admin: TestClient, operator: TestClient, huella: str
) -> None:
    creada = admin.post(
        f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella)
    ).json()

    respuesta = operator.get(f"/api/v1/agent-runs/{creada['agent_run_id']}")

    assert respuesta.status_code == 200
    assert respuesta.json()["agent_run_id"] == creada["agent_run_id"]


# --- Adaptador sin configurar ------------------------------------------------


def test_sin_binario_configurado_el_endpoint_responde_409(
    auth_env: None, api_keys: dict[Role, str], huella: str
) -> None:
    """Sin `AFA_CLAUDE_BINARY_PATH` no hay nada que lanzar.

    Aquí NO se sustituye `get_run_claude_agent`: se ejercita la dependencia real,
    que es la que decide si el adaptador está operativo.
    """
    app = create_app()
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[Role.ADMIN]
        respuesta = client.post(
            f"/api/v1/executions/{EJECUCION}/agents/claude", json=_cuerpo(huella)
        )

    assert respuesta.status_code == 409
    # El mensaje no dice qué ruta falta ni dónde debería estar.
    assert "/opt/" not in respuesta.text
    assert "AFA_CLAUDE_BINARY_PATH" not in respuesta.text


def test_consultar_resultados_funciona_aunque_no_haya_binario(
    auth_env: None, api_keys: dict[Role, str]
) -> None:
    """Leer no necesita el adaptador operativo."""
    app = create_app()
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[Role.OPERATOR]
        respuesta = client.get("/api/v1/agent-runs")

    assert respuesta.status_code == 200


# --- Serialización de un registro terminado ---------------------------------


def test_un_registro_con_plazo_vencido_se_serializa_sin_codigo(
    operator: TestClient, registro_agentes: RegistroDeAgentesFalso
) -> None:
    ahora = datetime.now(UTC)
    registro_agentes.update(
        AgentRunRecord(
            agent_run_id=AgentRunId(AGENT_RUN_INEXISTENTE),
            agent_run_request_id="p",
            execution_id=EJECUCION,
            workspace_id=WorkspaceId(WORKSPACE),
            project_key=ProjectKey.ERP,
            model=MODELO,
            status=AgentRunStatus.TIMED_OUT,
            timeout_seconds=900,
            started_at=ahora,
            requested_by="test-admin",
            prompt_digest="a" * 64,
            plan_fingerprint="b" * 64,
            prompt_chars=100,
            finished_at=ahora,
            duration_ms=900_000,
            output=CommandOutput(stdout="", stderr=""),
            changes=WorkspaceChanges(),
            warnings=("aviso de prueba",),
        )
    )

    respuesta = operator.get(f"/api/v1/agent-runs/{AGENT_RUN_INEXISTENTE}")

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["status"] == "timed_out"
    assert cuerpo["exit_code"] is None
    assert cuerpo["warnings"] == ["aviso de prueba"]
