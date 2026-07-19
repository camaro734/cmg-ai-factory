"""API del Command Runner: permisos, códigos de estado y qué NO se expone.

Los adaptadores se sustituyen por dobles en memoria: aquí se comprueba el
contrato HTTP. La integración real —procesos, worktrees y registro en disco—
está en tests/test_command_runner.py.

**El ejecutor falso no lanza nada.** Si un test hiciera correr un proceso de
verdad desde aquí, este fichero dejaría de comprobar el contrato para comprobar
otra cosa.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.deps import (
    get_command_executor,
    get_command_lock,
    get_command_run_registry,
    get_execution_registry,
    get_project_catalog,
    get_workspace_git,
    get_workspace_registry,
)
from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.command_run import (
    CommandRunId,
    CommandRunRecord,
)
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import (
    CommandName,
    ProjectCommand,
    ProjectCommandSet,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata, ProjectToolchain
from app.domain.entities.role import Role
from app.domain.entities.workspace import (
    WorkspaceId,
    WorkspaceRecord,
    WorktreeEntry,
)
from app.domain.ports.command_executor import (
    CommandExecutor,
    CommandInvocation,
    RawCommandResult,
)
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError
from app.domain.ports.command_run_registry import (
    CommandRunAlreadyExistsError,
    CommandRunRegistry,
)
from app.main import create_app
from tests.conftest import REPOSITORIO_DE_PRUEBA
from tests.test_executions_api import RegistroDeEjecucionesFalso
from tests.test_workspaces_api import CatalogoFalso, GitFalso, RegistroFalso

RAIZ = Path("/opt/cmg-ai-factory")
RAMA = "ai/task/comandos"
EJECUCION = "exec--comandos--0123456789ab"
WORKSPACE = "erp--task-comandos--0123456789ab"

RUN_INEXISTENTE = "run--lint--0123456789ab"


# --- Dobles -----------------------------------------------------------------


class EjecutorFalso(CommandExecutor):
    """No lanza procesos. Registra qué se le pidió ejecutar."""

    def __init__(self) -> None:
        self.invocaciones: list[CommandInvocation] = []
        self.resultado = RawCommandResult(
            exit_code=0,
            timed_out=False,
            stdout="todo bien",
            stderr="",
            duration_ms=12,
        )

    def run(self, invocation: CommandInvocation) -> RawCommandResult:
        self.invocaciones.append(invocation)
        return self.resultado


class RegistroDeComandosFalso(CommandRunRegistry):
    def __init__(self) -> None:
        self.registros: dict[str, CommandRunRecord] = {}

    def save_new(self, record: CommandRunRecord) -> None:
        if record.run_id.value in self.registros:
            raise CommandRunAlreadyExistsError(record.run_id.value)
        self.registros[record.run_id.value] = record

    def update(self, record: CommandRunRecord) -> None:
        self.registros[record.run_id.value] = record

    def get(self, run_id: CommandRunId) -> CommandRunRecord | None:
        return self.registros.get(run_id.value)

    def list_all(self) -> tuple[CommandRunRecord, ...]:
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
        commands=ProjectCommandSet(
            commands=(
                ProjectCommand(name=CommandName.TEST, argv=("pytest", "-q"), workdir="."),
                ProjectCommand(name=CommandName.LINT, argv=("ruff", "check", "."), workdir="."),
                ProjectCommand(
                    name=CommandName.COMPOSE_CONFIG,
                    argv=("docker", "compose", "config", "-q"),
                    workdir=".",
                ),
            )
        ),
        capabilities=ProjectCapabilities(
            frozenset({Capability.READ, Capability.CREATE_WORKSPACE, Capability.RUN_TESTS})
        ),
        toolchain=ProjectToolchain(test_framework="pytest"),
    )


@pytest.fixture
def registro_ejecuciones() -> RegistroDeEjecucionesFalso:
    registro = RegistroDeEjecucionesFalso()
    ahora = datetime.now(UTC)
    registro.save_new(
        ExecutionRecord(
            execution_id=ExecutionId(EJECUCION),
            work_request_id="peticion-comandos",
            project_key=ProjectKey.ERP,
            agent=AgentRole.DEVELOPER,
            risk=RiskLevel.LOW,
            requires_human_approval=False,
            steps=(ExecutionStep(order=1, kind=PlanStepKind.RUN_VERIFICATIONS),),
            step_count=1,
            plan_fingerprint="f" * 64,
            description_digest="abc123",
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
def registro_comandos() -> RegistroDeComandosFalso:
    return RegistroDeComandosFalso()


@pytest.fixture
def bloqueo() -> BloqueoFalso:
    return BloqueoFalso()


def _cliente(
    role: Role,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    registro_workspaces: RegistroFalso,
    git_falso: GitFalso,
    registro_comandos: RegistroDeComandosFalso,
    ejecutor: EjecutorFalso,
    bloqueo: BloqueoFalso,
) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_project_catalog] = lambda: CatalogoFalso(proyecto)
    app.dependency_overrides[get_execution_registry] = lambda: registro_ejecuciones
    app.dependency_overrides[get_workspace_registry] = lambda: registro_workspaces
    app.dependency_overrides[get_workspace_git] = lambda: git_falso
    app.dependency_overrides[get_command_run_registry] = lambda: registro_comandos
    app.dependency_overrides[get_command_executor] = lambda: ejecutor
    app.dependency_overrides[get_command_lock] = lambda: bloqueo
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


@pytest.fixture
def admin(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    registro_workspaces: RegistroFalso,
    git_falso: GitFalso,
    registro_comandos: RegistroDeComandosFalso,
    ejecutor: EjecutorFalso,
    bloqueo: BloqueoFalso,
) -> Iterator[TestClient]:
    yield from _cliente(
        Role.ADMIN,
        api_keys,
        proyecto,
        registro_ejecuciones,
        registro_workspaces,
        git_falso,
        registro_comandos,
        ejecutor,
        bloqueo,
    )


@pytest.fixture
def operator(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    registro_workspaces: RegistroFalso,
    git_falso: GitFalso,
    registro_comandos: RegistroDeComandosFalso,
    ejecutor: EjecutorFalso,
    bloqueo: BloqueoFalso,
) -> Iterator[TestClient]:
    yield from _cliente(
        Role.OPERATOR,
        api_keys,
        proyecto,
        registro_ejecuciones,
        registro_workspaces,
        git_falso,
        registro_comandos,
        ejecutor,
        bloqueo,
    )


@pytest.fixture
def viewer(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    registro_ejecuciones: RegistroDeEjecucionesFalso,
    registro_workspaces: RegistroFalso,
    git_falso: GitFalso,
    registro_comandos: RegistroDeComandosFalso,
    ejecutor: EjecutorFalso,
    bloqueo: BloqueoFalso,
) -> Iterator[TestClient]:
    yield from _cliente(
        Role.VIEWER,
        api_keys,
        proyecto,
        registro_ejecuciones,
        registro_workspaces,
        git_falso,
        registro_comandos,
        ejecutor,
        bloqueo,
    )


def _lanzar(client: TestClient, comando: str = "lint", peticion: str = "run-1"):
    return client.post(
        f"/api/v1/executions/{EJECUCION}/commands/{comando}",
        json={"run_request_id": peticion},
    )


# --- Permisos ---------------------------------------------------------------


def test_admin_puede_lanzar_un_comando(admin: TestClient, ejecutor: EjecutorFalso) -> None:
    respuesta = _lanzar(admin)

    assert respuesta.status_code == 201
    assert len(ejecutor.invocaciones) == 1


def test_operator_no_puede_lanzar_comandos(operator: TestClient, ejecutor: EjecutorFalso) -> None:
    """Ejecutar código del proyecto es de admin; leer el resultado, no."""
    respuesta = _lanzar(operator)

    assert respuesta.status_code == 403
    assert ejecutor.invocaciones == []


def test_viewer_no_puede_lanzar_comandos(viewer: TestClient) -> None:
    assert _lanzar(viewer).status_code == 403


def test_operator_puede_consultar_resultados(operator: TestClient) -> None:
    assert operator.get("/api/v1/command-runs").status_code == 200


def test_viewer_no_puede_consultar_resultados(viewer: TestClient) -> None:
    assert viewer.get("/api/v1/command-runs").status_code == 403


def test_sin_credencial_no_se_lanza_nada(
    anonymous_client: TestClient, ejecutor: EjecutorFalso
) -> None:
    respuesta = anonymous_client.post(
        f"/api/v1/executions/{EJECUCION}/commands/lint",
        json={"run_request_id": "run-anonimo"},
    )

    assert respuesta.status_code == 401
    assert ejecutor.invocaciones == []


def test_el_permiso_se_comprueba_antes_de_mirar_si_existe(operator: TestClient) -> None:
    """Un rol sin permiso no puede sondear qué ejecuciones hay."""
    respuesta = operator.post(
        "/api/v1/executions/exec--no-existe--0123456789ab/commands/lint",
        json={"run_request_id": "run-sondeo"},
    )

    assert respuesta.status_code == 403


# --- Contrato ---------------------------------------------------------------


def test_la_respuesta_lleva_el_resultado_completo(admin: TestClient) -> None:
    cuerpo = _lanzar(admin).json()

    assert cuerpo["status"] == "succeeded"
    assert cuerpo["exit_code"] == 0
    assert cuerpo["execution_id"] == EJECUCION
    assert cuerpo["workspace_id"] == WORKSPACE
    assert cuerpo["project_key"] == "erp"
    assert cuerpo["command_name"] == "lint"
    assert cuerpo["duration_ms"] == 12
    assert cuerpo["stdout"] == "todo bien"
    assert cuerpo["requested_by"] == "test-admin"


def test_el_autor_sale_de_la_credencial_no_del_cuerpo(admin: TestClient) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/commands/lint",
        json={"run_request_id": "run-suplantado", "requested_by": "otra-persona"},
    )

    assert respuesta.json()["requested_by"] == "test-admin"


def test_el_run_request_id_es_obligatorio(admin: TestClient) -> None:
    respuesta = admin.post(f"/api/v1/executions/{EJECUCION}/commands/lint", json={})

    assert respuesta.status_code == 422


def test_no_se_aceptan_argumentos_del_cliente(admin: TestClient, ejecutor: EjecutorFalso) -> None:
    """El argv sale del catálogo. Lo que mande el cliente se ignora."""
    admin.post(
        f"/api/v1/executions/{EJECUCION}/commands/lint",
        json={
            "run_request_id": "run-inyeccion",
            "argv": ["rm", "-rf", "/"],
            "workdir": "/etc",
            "env": {"AFA_API_KEYS": "robame"},
        },
    )

    invocacion = ejecutor.invocaciones[0]
    assert invocacion.argv == ("ruff", "check", ".")
    assert invocacion.cwd == RAIZ / "workspaces" / "erp" / WORKSPACE


def test_se_consulta_un_resultado_por_su_identificador(admin: TestClient) -> None:
    run_id = _lanzar(admin).json()["run_id"]

    respuesta = admin.get(f"/api/v1/command-runs/{run_id}")

    assert respuesta.status_code == 200
    assert respuesta.json()["run_id"] == run_id


def test_un_resultado_inexistente_da_404(admin: TestClient) -> None:
    assert admin.get(f"/api/v1/command-runs/{RUN_INEXISTENTE}").status_code == 404


def test_un_identificador_mal_formado_da_404_no_422(admin: TestClient) -> None:
    """No existe y está mal escrito son el mismo caso para quien llama."""
    assert admin.get("/api/v1/command-runs/../../etc/passwd").status_code == 404


def test_el_listado_incluye_lo_ejecutado(admin: TestClient) -> None:
    _lanzar(admin, peticion="run-a")
    _lanzar(admin, peticion="run-b")

    cuerpo = admin.get("/api/v1/command-runs").json()

    assert len(cuerpo["command_runs"]) == 2


# --- Rechazos ---------------------------------------------------------------


def test_compose_config_se_rechaza_con_409(admin: TestClient, ejecutor: EjecutorFalso) -> None:
    respuesta = _lanzar(admin, comando="compose_config", peticion="run-docker")

    assert respuesta.status_code == 409
    assert "Docker" in respuesta.json()["detail"]
    assert ejecutor.invocaciones == []


def test_un_comando_libre_da_404(admin: TestClient, ejecutor: EjecutorFalso) -> None:
    respuesta = _lanzar(admin, comando="bash", peticion="run-libre")

    assert respuesta.status_code == 404
    assert ejecutor.invocaciones == []


def test_una_cadena_de_shell_no_es_un_comando(admin: TestClient, ejecutor: EjecutorFalso) -> None:
    respuesta = admin.post(
        f"/api/v1/executions/{EJECUCION}/commands/lint%3B%20rm%20-rf%20%2F",
        json={"run_request_id": "run-shell"},
    )

    assert respuesta.status_code == 404
    assert ejecutor.invocaciones == []


def test_una_ejecucion_no_preparada_da_409(
    admin: TestClient, registro_ejecuciones: RegistroDeEjecucionesFalso
) -> None:
    from dataclasses import replace

    registro_ejecuciones.registros[EJECUCION] = replace(
        registro_ejecuciones.registros[EJECUCION], status=ExecutionStatus.READY
    )

    respuesta = _lanzar(admin, peticion="run-no-preparada")

    assert respuesta.status_code == 409
    assert "prepared" in respuesta.json()["detail"]


def test_un_run_request_id_repetido_da_409(admin: TestClient) -> None:
    _lanzar(admin, peticion="run-repetido")

    respuesta = _lanzar(admin, peticion="run-repetido")

    assert respuesta.status_code == 409


def test_un_comando_en_curso_da_409(
    admin: TestClient, bloqueo: BloqueoFalso, ejecutor: EjecutorFalso
) -> None:
    bloqueo.ocupado = True

    respuesta = _lanzar(admin, peticion="run-concurrente")

    assert respuesta.status_code == 409
    assert "en curso" in respuesta.json()["detail"]
    assert ejecutor.invocaciones == []


def test_un_workspace_que_no_es_worktree_da_409(
    admin: TestClient, git_falso: GitFalso, ejecutor: EjecutorFalso
) -> None:
    git_falso.worktrees = [
        WorktreeEntry(path=RAIZ / "projects" / "erp", branch="main", is_main=True)
    ]

    respuesta = _lanzar(admin, peticion="run-sin-worktree")

    assert respuesta.status_code == 409
    assert ejecutor.invocaciones == []


# --- Lo que la respuesta NO expone -----------------------------------------


def test_la_respuesta_no_expone_rutas(admin: TestClient) -> None:
    cuerpo = _lanzar(admin).text

    assert "/opt/" not in cuerpo
    assert "workspaces/erp" not in cuerpo


def test_la_respuesta_no_expone_el_argv_ni_el_entorno(admin: TestClient) -> None:
    """El argv vive en el catálogo, tras `read:project_commands`."""
    cuerpo = _lanzar(admin).json()

    assert "argv" not in cuerpo
    assert "env" not in cuerpo
    assert "workdir" not in cuerpo
    assert "cwd" not in cuerpo


def test_la_respuesta_no_expone_secretos_de_la_salida(
    admin: TestClient, ejecutor: EjecutorFalso
) -> None:
    from dataclasses import replace

    ejecutor.resultado = replace(
        ejecutor.resultado,
        stdout="AFA_API_KEYS=clave-que-no-debe-salir",
        stderr="fallo en /opt/cmg-ai-factory/projects/erp/app.py",
    )

    cuerpo = _lanzar(admin, peticion="run-sucio").json()

    assert "clave-que-no-debe-salir" not in cuerpo["stdout"]
    assert "<redactado>" in cuerpo["stdout"]
    assert "/opt/" not in cuerpo["stderr"]


def test_la_salida_enorme_se_recorta_en_la_respuesta(
    admin: TestClient, ejecutor: EjecutorFalso
) -> None:
    from dataclasses import replace

    ejecutor.resultado = replace(ejecutor.resultado, stdout="x" * 100_000)

    cuerpo = _lanzar(admin, peticion="run-enorme").json()

    assert cuerpo["stdout_truncated"] is True
    assert len(cuerpo["stdout"].encode("utf-8")) <= 8 * 1024
