"""La fase de verificación de la Entrega bloquea si algo falla (ADR 0011/0009).

Extremo a extremo: workspace real, `SandboxedCommandExecutor` real ejecutando
`python3`, registros en disco. Solo se sustituyen la forja y el publicador de
git, que no son el objeto de esta prueba.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.use_cases.delivery_commands import PublishExecution
from app.application.use_cases.workspace_commands import CreateWorkspace
from app.core.exceptions import ConflictError
from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.agent import AgentRole
from app.domain.entities.agent_run import (
    AgentRunRecord,
    AgentRunStatus,
    WorkspaceChanges,
)
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.command_run import CommandOutput, CommandRunStatus
from app.domain.entities.delivery import (
    DeliveryCommandKind,
    DeliveryPhaseName,
    DeliveryPhaseStatus,
    DeliveryStatus,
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
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.workspace import Workspace, WorkspaceId
from app.domain.ports.git_provider import GitProvider, PullRequest, RemoteRepository
from app.domain.ports.git_publisher import GitPublisher
from app.domain.services import agent_run_rules
from app.infrastructure.git.local_workspace_git import LocalWorkspaceGit
from app.infrastructure.process.sandboxed_command_executor import SandboxedCommandExecutor
from app.infrastructure.state.file_command_lock import FileCommandLock
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry
from tests.conftest import REPOSITORIO_DE_PRUEBA, CatalogoDeUnProyecto

RAMA = "ai/task/entrega"
EJECUCION = "exec--entrega--0123456789ab"
PATH_DE_PRUEBA = "/usr/local/bin:/usr/bin:/bin"


class PublicadorFalso(GitPublisher):
    """Registra si se llegó a llamar. No toca git de verdad."""

    name = "publicador-falso"

    def __init__(self) -> None:
        self.commits: list[str] = []
        self.pushes: list[str] = []

    def commit_all(self, *, workspace_path: Path, branch: str, message: str) -> str:
        self.commits.append(branch)
        return "abc1234"

    def push_branch(self, *, repository: Path, branch: str) -> None:
        self.pushes.append(branch)


class ForjaFalsa(GitProvider):
    """Registra si se llegó a abrir un Pull Request. No habla con GitHub."""

    name = "forja-falsa"

    def __init__(self) -> None:
        self.pull_requests: list[str] = []

    async def create_repository(
        self, owner: str, name: str, *, private: bool, description: str
    ) -> RemoteRepository:
        raise AssertionError("La entrega no crea repositorios en la forja.")

    async def create_branch(self, repository: str, branch: str, base: str) -> None:
        raise AssertionError("La entrega no crea ramas en la forja.")

    async def open_pull_request(
        self,
        repository: str,
        *,
        branch: str,
        base: str,
        title: str,
        body: str,
    ) -> PullRequest:
        self.pull_requests.append(branch)
        return PullRequest(number=1, url="https://example.invalid/pr/1", title=title, branch=branch)

    async def merge_pull_request(self, repository: str, *, number: int, method: str) -> None:
        raise AssertionError("La entrega no fusiona: eso es la aprobación de un clic (ADR 0017).")

    async def close_pull_request(self, repository: str, *, number: int, comment: str) -> None:
        raise AssertionError("La entrega no cierra Pull Requests.")


def _comando_lint() -> ProjectCommand:
    return ProjectCommand(name=CommandName.LINT, argv=("python3", "verificar.py"), workdir=".")


def _comando_prepare_backend() -> ProjectCommand:
    return ProjectCommand(
        name=CommandName.PREPARE_BACKEND, argv=("python3", "preparar.py"), workdir="."
    )


@pytest.fixture
def proyecto_con_verificacion(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto con verificación",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        commands=ProjectCommandSet(commands=(_comando_lint(),)),
        capabilities=ProjectCapabilities(frozenset({Capability.READ, Capability.CREATE_WORKSPACE})),
    )


@pytest.fixture
def proyecto_con_preparacion(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    """Declara 'prepare_backend' además de 'lint': la preparación corre antes."""
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto con preparación",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        commands=ProjectCommandSet(commands=(_comando_lint(), _comando_prepare_backend())),
        capabilities=ProjectCapabilities(frozenset({Capability.READ, Capability.CREATE_WORKSPACE})),
    )


@pytest.fixture
def proyecto_sin_verificacion(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    """Como 'erp' en el catálogo real: sin ningún comando de verificación."""
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto sin verificación",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        capabilities=ProjectCapabilities(frozenset({Capability.READ, Capability.CREATE_WORKSPACE})),
    )


@pytest.fixture
def workspace_git() -> LocalWorkspaceGit:
    return LocalWorkspaceGit()


@pytest.fixture
def workspace_registry(tmp_path: Path) -> JsonWorkspaceRegistry:
    return JsonWorkspaceRegistry(tmp_path / "state" / "workspaces")


@pytest.fixture
def ejecutor(tmp_path: Path) -> SandboxedCommandExecutor:
    return SandboxedCommandExecutor(path=PATH_DE_PRUEBA, home=tmp_path / "state" / "command-home")


@pytest.fixture
def bloqueo(tmp_path: Path) -> FileCommandLock:
    return FileCommandLock(tmp_path / "state" / "locks")


@pytest.fixture
def agent_runs(tmp_path: Path) -> JsonAgentRunRegistry:
    return JsonAgentRunRegistry(tmp_path / "state" / "agent_runs")


def _workspace_preparado(
    proyecto: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> Workspace:
    return CreateWorkspace(
        CatalogoDeUnProyecto(proyecto), workspace_git, workspace_registry
    ).execute(project_key=proyecto.key.value, branch=RAMA, created_by="test-admin")


def _ejecucion_preparada(workspace: Workspace) -> ExecutionRecord:
    ahora = datetime.now(UTC)
    return ExecutionRecord(
        execution_id=ExecutionId(EJECUCION),
        work_request_id="peticion-entrega",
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
        workspace_id=workspace.record.workspace_id,
    )


def _agent_run_con_cambios(execution_id: str, workspace_id: WorkspaceId) -> AgentRunRecord:
    ahora = datetime.now(UTC)
    return AgentRunRecord(
        agent_run_id=agent_run_rules.build_agent_run_id("peticion-agente"),
        agent_run_request_id="peticion-agente",
        execution_id=execution_id,
        workspace_id=workspace_id,
        project_key=ProjectKey.ERP,
        model="claude-sonnet-5",
        status=AgentRunStatus.SUCCEEDED,
        timeout_seconds=900,
        started_at=ahora,
        requested_by="test-admin",
        prompt_digest="d" * 64,
        plan_fingerprint="f" * 64,
        prompt_chars=42,
        finished_at=ahora,
        exit_code=0,
        duration_ms=10,
        output=CommandOutput(),
        changes=WorkspaceChanges(files_modified=1, lines_added=3, lines_removed=1, paths=("a.py",)),
    )


def _escribir_verificacion(workspace: Path, *, exit_code: int) -> None:
    (workspace / "verificar.py").write_text(
        "import sys\n"
        "print('lint: revisando el código')\n"
        "print('lint: sin problemas', file=sys.stderr)\n"
        f"raise SystemExit({exit_code})\n",
        encoding="utf-8",
    )


def _escribir_preparacion(workspace: Path, *, exit_code: int) -> None:
    (workspace / "preparar.py").write_text(
        "import sys\n"
        "print('preparando dependencias del backend')\n"
        "print('fallo al resolver el lockfile', file=sys.stderr)\n"
        f"raise SystemExit({exit_code})\n",
        encoding="utf-8",
    )


def _entrega(
    proyecto: ProjectMetadata,
    workspace: Workspace,
    ejecuciones: JsonExecutionRegistry,
    workspace_registry: JsonWorkspaceRegistry,
    workspace_git: LocalWorkspaceGit,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    publicador: PublicadorFalso,
    forja: ForjaFalsa,
) -> PublishExecution:
    return PublishExecution(
        CatalogoDeUnProyecto(proyecto),
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        publicador,
        forja,
        bloqueo,
        ejecutor,
    )


# --- Una verificación fallida bloquea la entrega entera ---------------------


@pytest.mark.anyio
async def test_una_verificacion_fallida_bloquea_la_entrega_entera(
    proyecto_con_verificacion: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    workspace = _workspace_preparado(proyecto_con_verificacion, workspace_git, workspace_registry)
    _escribir_verificacion(workspace.record.path, exit_code=1)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    entrega = _entrega(
        proyecto_con_verificacion,
        workspace,
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        publicador,
        forja,
    )

    resultado = await entrega.execute(EJECUCION, requested_by="test-admin")

    assert resultado.status is DeliveryStatus.FAILED
    assert resultado.phases[0].name is DeliveryPhaseName.VERIFY
    assert resultado.phases[0].status is DeliveryPhaseStatus.FAILED
    assert "lint" in (resultado.phases[0].detail or "")
    assert [f.status for f in resultado.phases[1:]] == [DeliveryPhaseStatus.SKIPPED] * 3
    assert resultado.pull_request is None

    # Nada de git ni de la forja se llegó a invocar.
    assert publicador.commits == []
    assert publicador.pushes == []
    assert forja.pull_requests == []


# --- Verificaciones que pasan permiten continuar --------------------------


@pytest.mark.anyio
async def test_las_verificaciones_que_pasan_permiten_completar_la_entrega(
    proyecto_con_verificacion: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    workspace = _workspace_preparado(proyecto_con_verificacion, workspace_git, workspace_registry)
    _escribir_verificacion(workspace.record.path, exit_code=0)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    entrega = _entrega(
        proyecto_con_verificacion,
        workspace,
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        publicador,
        forja,
    )

    resultado = await entrega.execute(EJECUCION, requested_by="test-admin")

    assert resultado.status is DeliveryStatus.SUCCEEDED
    assert [f.status for f in resultado.phases] == [DeliveryPhaseStatus.SUCCEEDED] * 4
    assert resultado.pull_request is not None
    assert publicador.commits == [RAMA]
    assert publicador.pushes == [RAMA]
    assert forja.pull_requests == [RAMA]


# --- Sin comandos de verificación declarados, no hay nada que bloquee ------


@pytest.mark.anyio
async def test_un_proyecto_sin_comandos_de_verificacion_no_bloquea_la_entrega(
    proyecto_sin_verificacion: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    workspace = _workspace_preparado(proyecto_sin_verificacion, workspace_git, workspace_registry)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    entrega = _entrega(
        proyecto_sin_verificacion,
        workspace,
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        publicador,
        forja,
    )

    resultado = await entrega.execute(EJECUCION, requested_by="test-admin")

    assert resultado.status is DeliveryStatus.SUCCEEDED
    assert resultado.phases[0].status is DeliveryPhaseStatus.SUCCEEDED
    assert resultado.phases[0].detail is not None
    assert "no declara" in resultado.phases[0].detail


# --- Nada de lo que ejecuta la verificación es un comando libre -------------


@pytest.mark.anyio
async def test_compose_config_declarado_no_se_ejecuta_como_verificacion(
    repositorio_temporal: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
) -> None:
    """D1 se respeta también aquí: bloqueado, aunque sea el único declarado."""
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    proyecto = ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto con compose_config",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        commands=ProjectCommandSet(
            commands=(
                ProjectCommand(
                    name=CommandName.COMPOSE_CONFIG,
                    argv=("docker", "compose", "config", "-q"),
                    workdir=".",
                ),
            )
        ),
        capabilities=ProjectCapabilities(frozenset({Capability.READ, Capability.CREATE_WORKSPACE})),
    )
    workspace = _workspace_preparado(proyecto, workspace_git, workspace_registry)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    entrega = _entrega(
        proyecto,
        workspace,
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        PublicadorFalso(),
        ForjaFalsa(),
    )

    resultado = await entrega.execute(EJECUCION, requested_by="test-admin")

    # No se ejecuta nada (docker probablemente ni exista en la máquina de test),
    # así que la entrega se completa como si no hubiera comandos declarados.
    assert resultado.status is DeliveryStatus.SUCCEEDED
    assert resultado.phases[0].status is DeliveryPhaseStatus.SUCCEEDED


# --- Un workspace no gestionado no llega ni a verificar ---------------------


@pytest.mark.anyio
async def test_sin_workspace_gestionado_no_se_verifica_nada(
    proyecto_con_verificacion: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    workspace = _workspace_preparado(proyecto_con_verificacion, workspace_git, workspace_registry)
    _escribir_verificacion(workspace.record.path, exit_code=0)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    registro_vacio = JsonWorkspaceRegistry(tmp_path / "state" / "vacio")
    entrega = _entrega(
        proyecto_con_verificacion,
        workspace,
        ejecuciones,
        registro_vacio,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        PublicadorFalso(),
        ForjaFalsa(),
    )

    with pytest.raises(ConflictError, match="no gestionado"):
        await entrega.execute(EJECUCION, requested_by="test-admin")


# --- La preparación de dependencias corre antes de verificar -----------------


@pytest.mark.anyio
async def test_una_preparacion_fallida_bloquea_la_entrega_entera(
    proyecto_con_preparacion: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    """Si 'prepare_backend' falla, ni siquiera se intenta el lint: mismo bloqueo
    que una verificación fallida (commit, push y Pull Request se saltan)."""
    workspace = _workspace_preparado(proyecto_con_preparacion, workspace_git, workspace_registry)
    _escribir_preparacion(workspace.record.path, exit_code=1)
    _escribir_verificacion(workspace.record.path, exit_code=0)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    entrega = _entrega(
        proyecto_con_preparacion,
        workspace,
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        publicador,
        forja,
    )

    resultado = await entrega.execute(EJECUCION, requested_by="test-admin")

    assert resultado.status is DeliveryStatus.FAILED
    assert resultado.phases[0].name is DeliveryPhaseName.VERIFY
    assert resultado.phases[0].status is DeliveryPhaseStatus.FAILED
    assert "prepare_backend" in (resultado.phases[0].detail or "")
    assert [f.status for f in resultado.phases[1:]] == [DeliveryPhaseStatus.SKIPPED] * 3
    assert resultado.pull_request is None

    # Nada de git ni de la forja se llegó a invocar.
    assert publicador.commits == []
    assert publicador.pushes == []
    assert forja.pull_requests == []

    # El lint nunca llegó a lanzarse: solo hay un resultado de comando, el de
    # la preparación que falló.
    assert len(resultado.command_results) == 1
    preparacion = resultado.command_results[0]
    assert preparacion.kind is DeliveryCommandKind.PREPARE
    assert preparacion.command_name is CommandName.PREPARE_BACKEND
    assert preparacion.status is CommandRunStatus.FAILED
    assert preparacion.exit_code == 1
    assert "preparando dependencias del backend" in preparacion.output.stdout
    assert "fallo al resolver el lockfile" in preparacion.output.stderr


@pytest.mark.anyio
async def test_una_preparacion_exitosa_permite_verificar_y_ambas_quedan_registradas(
    proyecto_con_preparacion: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    agent_runs: JsonAgentRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    """'uv sync' corre antes que 'lint'; la entrega guarda el desenlace completo
    -stdout, stderr y código de salida- de las dos."""
    workspace = _workspace_preparado(proyecto_con_preparacion, workspace_git, workspace_registry)
    _escribir_preparacion(workspace.record.path, exit_code=0)
    _escribir_verificacion(workspace.record.path, exit_code=0)

    ejecuciones = JsonExecutionRegistry(tmp_path / "state" / "executions")
    ejecuciones.save_new(_ejecucion_preparada(workspace))
    agent_runs.save_new(_agent_run_con_cambios(EJECUCION, workspace.record.workspace_id))

    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    entrega = _entrega(
        proyecto_con_preparacion,
        workspace,
        ejecuciones,
        workspace_registry,
        workspace_git,
        agent_runs,
        ejecutor,
        bloqueo,
        publicador,
        forja,
    )

    resultado = await entrega.execute(EJECUCION, requested_by="test-admin")

    assert resultado.status is DeliveryStatus.SUCCEEDED
    assert [f.status for f in resultado.phases] == [DeliveryPhaseStatus.SUCCEEDED] * 4
    assert resultado.pull_request is not None

    assert len(resultado.command_results) == 2
    preparacion, verificacion = resultado.command_results

    assert preparacion.kind is DeliveryCommandKind.PREPARE
    assert preparacion.command_name is CommandName.PREPARE_BACKEND
    assert preparacion.status is CommandRunStatus.SUCCEEDED
    assert preparacion.exit_code == 0
    assert "preparando dependencias del backend" in preparacion.output.stdout

    assert verificacion.kind is DeliveryCommandKind.VERIFY
    assert verificacion.command_name is CommandName.LINT
    assert verificacion.status is CommandRunStatus.SUCCEEDED
    assert verificacion.exit_code == 0
    assert "lint: revisando el código" in verificacion.output.stdout

    # Nunca la ruta absoluta del workspace, sea del comando que sea.
    for comando in resultado.command_results:
        assert str(workspace.record.path) not in comando.output.stdout
        assert str(workspace.record.path) not in comando.output.stderr
