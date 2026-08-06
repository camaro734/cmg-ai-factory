"""Claude Code Adapter de extremo a extremo, con workspaces y git de verdad.

**Ningún test de este fichero lanza Claude Code ni consume API.** El ejecutor se
sustituye por un doble que registra lo que se le pidió y devuelve el resultado
que el test decida. Es una condición del hito (ADR 0010), no una comodidad: la
suite debe poder correr en cualquier máquina, sin credenciales y sin coste.

Lo que sí es real: el repositorio, el worktree, el registro en disco, los
bloqueos y la medición de cambios con git.

Nada ocurre bajo `/opt/cmg-ai-factory`: todo vive en `tmp_path`.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.use_cases.agent_run_commands import (
    GLOBAL_LOCK_KEY,
    RunClaudeAgent,
)
from app.application.use_cases.execution_commands import (
    ApproveExecution,
    CreateExecution,
    PrepareExecution,
)
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.exceptions import ConflictError, NotFoundError
from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.agent import AgentRole
from app.domain.entities.agent_run import AgentRunStatus
from app.domain.entities.execution import Execution, ExecutionStatus
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import PreferredAgent, ProjectMetadata
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_executor import AgentExecutor, AgentInvocation, RawAgentResult
from app.domain.ports.team_roster import TeamMember, TeamRoster
from app.domain.services import execution_rules
from app.infrastructure.git.local_workspace_change_inspector import (
    LocalWorkspaceChangeInspector,
)
from app.infrastructure.process.claude_code_executor import (
    START_FAILURE_MESSAGE,
    ClaudeCodeExecutor,
)
from app.infrastructure.state.file_command_lock import FileCommandLock
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from tests.conftest import REPOSITORIO_DE_PRUEBA, CatalogoDeUnProyecto

BINARIO = "/usr/bin/true"
MODELO = "claude-sonnet-5"
DESCRIPCION = "Añade una funcion de saludo al modulo de utilidades."
PETICION = "peticion-agente-1"

#: El catálogo de prueba solo declara ERP. Sin pista, el planificador resuelve a
#: 'factory' y la ejecución no se podría preparar.
PISTA = ProjectKey.ERP


# --- Dobles -----------------------------------------------------------------


class EjecutorFalso(AgentExecutor):
    """Registra la invocación y devuelve lo que el test decida.

    Puede además escribir en el workspace, para simular lo que haría un agente
    real y poder comprobar la medición de cambios.
    """

    def __init__(
        self,
        resultado: RawAgentResult | None = None,
        escribe: dict[str, str] | None = None,
        borra: tuple[str, ...] = (),
    ) -> None:
        self.invocaciones: list[AgentInvocation] = []
        self._resultado = resultado or RawAgentResult(
            exit_code=0, timed_out=False, stdout="listo", stderr="", duration_ms=42
        )
        self._escribe = escribe or {}
        self._borra = borra

    def run(self, invocation: AgentInvocation) -> RawAgentResult:
        self.invocaciones.append(invocation)

        for nombre, contenido in self._escribe.items():
            destino = invocation.cwd / nombre
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(contenido, encoding="utf-8")

        for nombre in self._borra:
            (invocation.cwd / nombre).unlink(missing_ok=True)

        return self._resultado

    @property
    def ultima(self) -> AgentInvocation:
        assert self.invocaciones, "El ejecutor no llegó a invocarse."
        return self.invocaciones[-1]


# --- Fixtures ---------------------------------------------------------------


@pytest.fixture
def proyecto_con_workspaces(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    """Sobrescribe el del conftest: aquí hace falta `modify_code` y modelos.

    Se declara un agente preferido por cada rol para que el test no dependa de
    cuál elija el planificador para una descripción concreta.
    """
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto de prueba",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspaces" / "erp",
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
def agent_run_registry(tmp_path: Path) -> JsonAgentRunRegistry:
    return JsonAgentRunRegistry(tmp_path / "state" / "agent_runs")


@pytest.fixture
def bloqueo(tmp_path: Path) -> FileCommandLock:
    return FileCommandLock(tmp_path / "state" / "locks")


@pytest.fixture
def inspector() -> LocalWorkspaceChangeInspector:
    return LocalWorkspaceChangeInspector()


@pytest.fixture
def ejecutor() -> EjecutorFalso:
    return EjecutorFalso()


@pytest.fixture
def lanzar_agente(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    ejecutor: EjecutorFalso,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
) -> RunClaudeAgent:
    return RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )


def _preparar(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    descripcion: str = DESCRIPCION,
    work_request_id: str = "req-agente-1",
) -> tuple[Execution, str]:
    """Deja una ejecución en `prepared` y devuelve también su huella de plan."""
    from app.domain.entities.work_request import WorkRequest

    plan = planificador.execute(
        WorkRequest(id=work_request_id, description=descripcion, project_hint=PISTA)
    )
    huella = execution_rules.plan_fingerprint(plan)

    ejecucion = crear_ejecucion.execute(
        work_request_id=work_request_id,
        description=descripcion,
        project_hint=PISTA,
        plan_fingerprint=huella,
        created_by="test-admin",
    )

    if ejecucion.record.status is ExecutionStatus.PENDING_APPROVAL:
        ejecucion = aprobar_ejecucion.execute(
            ejecucion.record.execution_id.value, approved_by="test-admin"
        )

    ejecucion = preparar_ejecucion.execute(
        ejecucion.record.execution_id.value, prepared_by="test-admin"
    )
    assert ejecucion.record.status is ExecutionStatus.PREPARED
    return ejecucion, huella


@pytest.fixture
def preparada(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> tuple[Execution, str]:
    return _preparar(crear_ejecucion, aprobar_ejecucion, preparar_ejecucion, planificador)


# --- Camino feliz -----------------------------------------------------------


def test_una_ejecucion_correcta_queda_registrada(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str]
) -> None:
    ejecucion, huella = preparada

    record = lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.status is AgentRunStatus.SUCCEEDED
    assert record.exit_code == 0
    assert record.model == MODELO
    assert record.agent_run_id.value.startswith("arun--claude--")
    assert record.requested_by == "test-admin"
    assert record.finished_at is not None


def test_el_agente_se_ejecuta_dentro_del_workspace(
    lanzar_agente: RunClaudeAgent,
    preparada: tuple[Execution, str],
    ejecutor: EjecutorFalso,
    proyecto_con_workspaces: ProjectMetadata,
) -> None:
    """Ni el repositorio principal, ni nada fuera del área de workspaces."""
    ejecucion, huella = preparada
    lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    cwd = ejecutor.ultima.cwd
    assert cwd.is_relative_to(proyecto_con_workspaces.workspace_path)
    assert not cwd.is_relative_to(proyecto_con_workspaces.local_path)


def test_el_repositorio_principal_queda_intacto(
    lanzar_agente: RunClaudeAgent,
    preparada: tuple[Execution, str],
    proyecto_con_workspaces: ProjectMetadata,
) -> None:
    """Byte a byte, en su rama y limpio."""
    repo = proyecto_con_workspaces.local_path
    antes = (repo / "README.md").read_bytes()

    ejecucion, huella = preparada
    lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert (repo / "README.md").read_bytes() == antes

    import subprocess

    estado = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
    )
    assert estado.stdout.strip() == ""

    rama = subprocess.run(
        ["git", "branch", "--show-current"], cwd=repo, capture_output=True, text=True, check=True
    )
    assert rama.stdout.strip() == "main"


# --- El argv -----------------------------------------------------------------


def test_el_argv_lleva_los_flags_aprobados(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], ejecutor: EjecutorFalso
) -> None:
    ejecucion, huella = preparada
    lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    argv = ejecutor.ultima.argv
    assert argv[0] == BINARIO
    assert "--print" in argv
    assert "--safe-mode" in argv
    assert "--strict-mcp-config" in argv
    assert "--no-session-persistence" in argv
    assert "Read,Edit,Write,Glob,Grep" in argv
    # El modelo sale del catálogo, no de la petición.
    assert MODELO in argv


def test_el_argv_no_lleva_ningun_flag_peligroso(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], ejecutor: EjecutorFalso
) -> None:
    ejecucion, huella = preparada
    lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    argv = " ".join(ejecutor.ultima.argv)
    for flag in (
        "--add-dir",
        "--dangerously-skip-permissions",
        "--allow-dangerously-skip-permissions",
        "bypassPermissions",
        "--mcp-config",
    ):
        assert flag not in argv


def test_bash_no_esta_entre_las_herramientas(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], ejecutor: EjecutorFalso
) -> None:
    """Es la prohibición que sostiene todas las demás."""
    ejecucion, huella = preparada
    lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    argv = ejecutor.ultima.argv
    herramientas = argv[argv.index("--tools") + 1]
    assert "Bash" not in herramientas

    prohibidas = argv[argv.index("--disallowedTools") + 1]
    assert "Bash" in prohibidas


def test_el_prompt_va_por_stdin_y_no_por_argv(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], ejecutor: EjecutorFalso
) -> None:
    """`ps` es legible por cualquier proceso de la máquina."""
    ejecucion, huella = preparada
    lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    invocacion = ejecutor.ultima
    assert DESCRIPCION in invocacion.prompt
    for argumento in invocacion.argv:
        assert DESCRIPCION not in argumento


# --- La descripción se ata a la ejecución -----------------------------------


def test_una_descripcion_distinta_se_rechaza(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], ejecutor: EjecutorFalso
) -> None:
    """Aprobar una tarea inocua y ejecutar otra: esto es lo que lo impide."""
    ejecucion, huella = preparada

    with pytest.raises(ConflictError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description="Borra la base de datos de produccion.",
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )

    assert ejecutor.invocaciones == [], "No debe lanzarse ningún proceso."


def test_una_huella_distinta_se_rechaza(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], ejecutor: EjecutorFalso
) -> None:
    ejecucion, _ = preparada

    with pytest.raises(ConflictError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint="0" * 64,
            requested_by="test-admin",
        )

    assert ejecutor.invocaciones == []


def test_un_rechazo_no_deja_registro(
    lanzar_agente: RunClaudeAgent,
    preparada: tuple[Execution, str],
    agent_run_registry: JsonAgentRunRegistry,
) -> None:
    ejecucion, huella = preparada

    with pytest.raises(ConflictError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description="otra cosa completamente distinta",
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )

    assert agent_run_registry.list_all() == ()


@pytest.mark.parametrize("descripcion", ["", "   ", "hola\x00mundo"])
def test_una_descripcion_invalida_se_rechaza_en_el_dominio(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], descripcion: str
) -> None:
    ejecucion, huella = preparada

    with pytest.raises(DomainValidationError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description=descripcion,
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )


# --- Estado de la ejecución --------------------------------------------------


def test_no_se_lanza_si_la_ejecucion_no_esta_preparada(
    lanzar_agente: RunClaudeAgent,
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    ejecutor: EjecutorFalso,
) -> None:
    from app.domain.entities.work_request import WorkRequest

    plan = planificador.execute(
        WorkRequest(id="req-sin-preparar", description=DESCRIPCION, project_hint=PISTA)
    )
    huella = execution_rules.plan_fingerprint(plan)
    ejecucion = crear_ejecucion.execute(
        work_request_id="req-sin-preparar",
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        created_by="test-admin",
    )

    with pytest.raises(ConflictError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )

    assert ejecutor.invocaciones == []


def test_una_ejecucion_inexistente_da_no_encontrada(lanzar_agente: RunClaudeAgent) -> None:
    with pytest.raises(NotFoundError):
        lanzar_agente.execute(
            execution_id="exec--no-existe--0123456789ab",
            agent_run_request_id=PETICION,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint="0" * 64,
            requested_by="test-admin",
        )


def test_un_identificador_mal_formado_da_no_encontrada(lanzar_agente: RunClaudeAgent) -> None:
    with pytest.raises(NotFoundError):
        lanzar_agente.execute(
            execution_id="../../etc/passwd",
            agent_run_request_id=PETICION,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint="0" * 64,
            requested_by="test-admin",
        )


# --- Duplicados y bloqueos ---------------------------------------------------


def test_el_mismo_identificador_de_peticion_no_se_reutiliza(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str]
) -> None:
    ejecucion, huella = preparada
    argumentos = {
        "execution_id": ejecucion.record.execution_id.value,
        "agent_run_request_id": PETICION,
        "description": DESCRIPCION,
        "project_hint": PISTA,
        "plan_fingerprint": huella,
        "requested_by": "test-admin",
    }

    lanzar_agente.execute(**argumentos)  # type: ignore[arg-type]

    with pytest.raises(ConflictError):
        lanzar_agente.execute(**argumentos)  # type: ignore[arg-type]


def test_no_se_lanza_si_hay_un_comando_en_curso_para_esa_ejecucion(
    lanzar_agente: RunClaudeAgent,
    preparada: tuple[Execution, str],
    bloqueo: FileCommandLock,
    ejecutor: EjecutorFalso,
) -> None:
    """El bloqueo es el mismo que usa el Command Runner, a propósito."""
    ejecucion, huella = preparada

    with bloqueo.hold(ejecucion.record.execution_id.value), pytest.raises(ConflictError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )

    assert ejecutor.invocaciones == []


def test_no_se_lanza_un_segundo_agente_en_la_fabrica(
    lanzar_agente: RunClaudeAgent,
    preparada: tuple[Execution, str],
    bloqueo: FileCommandLock,
    ejecutor: EjecutorFalso,
) -> None:
    """Un solo agente a la vez, aunque sean ejecuciones distintas."""
    ejecucion, huella = preparada

    with bloqueo.hold(GLOBAL_LOCK_KEY), pytest.raises(ConflictError):
        lanzar_agente.execute(
            execution_id=ejecucion.record.execution_id.value,
            agent_run_request_id=PETICION,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )

    assert ejecutor.invocaciones == []


def test_los_bloqueos_se_liberan_tambien_si_el_agente_falla(
    preparada: tuple[Execution, str],
    lanzar_agente: RunClaudeAgent,
    ejecutor: EjecutorFalso,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    """Un bloqueo que solo se suelta en el camino feliz es una fuga."""
    ejecucion, huella = preparada
    ejecutor._resultado = RawAgentResult(  # noqa: SLF001 - se fuerza el desenlace
        exit_code=1, timed_out=False, stdout="", stderr="algo falló", duration_ms=5
    )

    record = lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )
    assert record.status is AgentRunStatus.FAILED

    # Los dos bloqueos deben poder tomarse de nuevo.
    with bloqueo.hold(ejecucion.record.execution_id.value), bloqueo.hold(GLOBAL_LOCK_KEY):
        pass

    directorio = tmp_path / "state" / "locks"
    assert list(directorio.glob("*.lock")) == []


# --- Medición de cambios -----------------------------------------------------


def test_se_detectan_los_ficheros_creados_por_el_agente(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
    preparada: tuple[Execution, str],
) -> None:
    ejecucion, huella = preparada
    ejecutor = EjecutorFalso(escribe={"nuevo.py": "print('hola')\n"})

    caso = RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )

    record = caso.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.changes is not None
    assert record.changes.files_created == 1
    assert "nuevo.py" in record.changes.paths


def test_se_cuentan_las_lineas_de_un_fichero_modificado(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
    preparada: tuple[Execution, str],
) -> None:
    """`--numstat` sí ve los ficheros ya seguidos."""
    ejecucion, huella = preparada
    ejecutor = EjecutorFalso(escribe={"README.md": "contenido\nlinea nueva\notra mas\n"})

    caso = RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )

    record = caso.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.changes is not None
    assert record.changes.files_modified == 1
    assert record.changes.lines_added == 2
    assert "README.md" in record.changes.paths


def test_un_agente_que_no_toca_nada_avisa(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str]
) -> None:
    from app.domain.services import agent_run_rules

    ejecucion, huella = preparada
    record = lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.changes is not None
    assert record.changes.is_empty
    assert agent_run_rules.NO_CHANGES_WARNING in record.warnings


def test_las_rutas_de_los_cambios_son_relativas(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
    preparada: tuple[Execution, str],
) -> None:
    ejecucion, huella = preparada
    ejecutor = EjecutorFalso(escribe={"src/hondo/fichero.py": "x = 1\n"})

    caso = RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )

    record = caso.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.changes is not None
    for ruta in record.changes.paths:
        assert not ruta.startswith("/")
        assert ".." not in ruta.split("/")


# --- Desenlaces --------------------------------------------------------------


def test_un_plazo_vencido_no_guarda_codigo_de_salida(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
    preparada: tuple[Execution, str],
) -> None:
    from app.domain.services import agent_run_rules

    ejecucion, huella = preparada
    ejecutor = EjecutorFalso(
        RawAgentResult(exit_code=None, timed_out=True, stdout="", stderr="", duration_ms=900_000)
    )

    caso = RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )

    record = caso.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.status is AgentRunStatus.TIMED_OUT
    assert record.exit_code is None
    assert agent_run_rules.TIMED_OUT_WARNING in record.warnings


def test_la_salida_no_conserva_rutas_absolutas(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
    preparada: tuple[Execution, str],
    proyecto_con_workspaces: ProjectMetadata,
) -> None:
    """Un agente menciona rutas en cuanto habla de un fichero."""
    ejecucion, huella = preparada
    workspace = ejecucion.record.workspace_id
    assert workspace is not None

    ejecutor = EjecutorFalso(
        RawAgentResult(
            exit_code=0,
            timed_out=False,
            stdout=f"He editado {proyecto_con_workspaces.local_path}/README.md",
            stderr="token=ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            duration_ms=10,
        )
    )

    caso = RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )

    record = caso.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert str(proyecto_con_workspaces.local_path) not in record.output.stdout
    assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in record.output.stderr
    assert "<redactado>" in record.output.stderr


# --- Lo que el registro NO guarda -------------------------------------------


def test_el_registro_en_disco_no_contiene_la_descripcion_ni_el_prompt(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], tmp_path: Path
) -> None:
    ejecucion, huella = preparada
    record = lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    fichero = tmp_path / "state" / "agent_runs" / f"{record.agent_run_id.value}.json"
    crudo = fichero.read_text(encoding="utf-8")

    assert DESCRIPCION not in crudo
    assert "REGLAS QUE NO PUEDES SALTARTE" not in crudo
    # Pero sí lo que permite correlacionar.
    datos = json.loads(crudo)
    assert datos["prompt_digest"] == record.prompt_digest
    assert datos["plan_fingerprint"] == huella
    assert datos["prompt_chars"] > 0


def test_el_registro_en_disco_no_contiene_rutas_absolutas(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], tmp_path: Path
) -> None:
    ejecucion, huella = preparada
    record = lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    fichero = tmp_path / "state" / "agent_runs" / f"{record.agent_run_id.value}.json"
    crudo = fichero.read_text(encoding="utf-8")

    assert str(tmp_path) not in crudo


def test_el_registro_tiene_permisos_restrictivos(
    lanzar_agente: RunClaudeAgent, preparada: tuple[Execution, str], tmp_path: Path
) -> None:
    ejecucion, huella = preparada
    record = lanzar_agente.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    directorio = tmp_path / "state" / "agent_runs"
    fichero = directorio / f"{record.agent_run_id.value}.json"

    assert oct(fichero.stat().st_mode)[-3:] == "600"
    assert oct(directorio.stat().st_mode)[-3:] == "700"


def test_el_estado_se_persiste_antes_de_lanzar_el_proceso(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    inspector: LocalWorkspaceChangeInspector,
    preparada: tuple[Execution, str],
) -> None:
    """Si el servidor cae a mitad, queda el rastro en 'running'."""
    ejecucion, huella = preparada
    visto: list[AgentRunStatus] = []

    class EjecutorQueMira(EjecutorFalso):
        def run(self, invocation: AgentInvocation) -> RawAgentResult:
            guardados = agent_run_registry.list_all()
            visto.extend(registro.status for registro in guardados)
            return super().run(invocation)

    caso = RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        EjecutorQueMira(),
        bloqueo,
        planificador,
        inspector,
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
    )

    caso.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert visto == [AgentRunStatus.RUNNING]


# --- El ejecutor de verdad (sin lanzar Claude) ------------------------------


def test_el_entorno_del_agente_es_exactamente_el_declarado(tmp_path: Path) -> None:
    """Añadir una variable aquí es una decisión de seguridad, y se ve en el diff."""
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )

    entorno = ejecutor._build_env()  # noqa: SLF001 - se comprueba justo esto

    assert set(entorno) == {
        "PATH",
        "HOME",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
        "LANG",
        "LC_ALL",
        "TZ",
        "CI",
        "NO_COLOR",
        "TERM",
        "GIT_TERMINAL_PROMPT",
        "GIT_ASKPASS",
        "GIT_SSH_COMMAND",
        "GIT_OPTIONAL_LOCKS",
    }
    assert entorno["GIT_SSH_COMMAND"] == "false"
    assert entorno["HOME"] == str(tmp_path / "agent-home")


def test_el_agente_no_hereda_ninguna_credencial_del_servidor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se ensucia el entorno del servidor y no debe llegar nada al hijo."""
    for variable in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GITHUB_TOKEN", "AFA_API_KEYS"):
        monkeypatch.setenv(variable, "valor-secreto-de-prueba")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agente-ssh")

    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    entorno = ejecutor._build_env()  # noqa: SLF001

    assert "valor-secreto-de-prueba" not in entorno.values()
    for variable in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "AFA_API_KEYS",
        "SSH_AUTH_SOCK",
    ):
        assert variable not in entorno


def test_el_path_del_agente_nunca_incluye_el_directorio_actual(tmp_path: Path) -> None:
    """`os.defpath` empieza por ':', que significa el workspace. No se usa."""
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    entorno = ejecutor._build_env()  # noqa: SLF001

    entradas = entorno["PATH"].split(":")
    assert "" not in entradas
    assert "." not in entradas


def test_si_el_binario_no_existe_el_fallo_es_seguro(tmp_path: Path) -> None:
    """Sin rutas, sin detalles de la credencial y sin excepción."""
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()

    resultado = ejecutor.run(
        AgentInvocation(
            argv=(str(tmp_path / "no-existe-claude"),),
            cwd=trabajo,
            timeout_seconds=5,
            prompt="hola",
        )
    )

    assert resultado.started is False
    assert resultado.exit_code is None
    assert resultado.stderr == START_FAILURE_MESSAGE
    # El mensaje no delata dónde se buscó ni por qué falló exactamente.
    assert str(tmp_path) not in resultado.stderr


def test_el_prompt_llega_por_stdin_al_proceso(tmp_path: Path) -> None:
    """Con `cat`, lo que entra por stdin sale por stdout: se ve que llegó."""
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()

    resultado = ejecutor.run(
        AgentInvocation(
            argv=("/bin/cat",),
            cwd=trabajo,
            timeout_seconds=10,
            prompt="PROMPT-DE-PRUEBA",
        )
    )

    assert resultado.exit_code == 0
    assert "PROMPT-DE-PRUEBA" in resultado.stdout


def test_el_agente_se_ejecuta_en_el_directorio_indicado(tmp_path: Path) -> None:
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()

    resultado = ejecutor.run(
        AgentInvocation(argv=("/bin/pwd",), cwd=trabajo, timeout_seconds=10, prompt="")
    )

    assert resultado.stdout.strip() == str(trabajo)


def test_un_proceso_que_se_pasa_del_plazo_se_mata(tmp_path: Path) -> None:
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    trabajo = tmp_path / "trabajo"
    trabajo.mkdir()

    inicio = datetime.now(UTC)
    resultado = ejecutor.run(
        AgentInvocation(argv=("/bin/sleep", "30"), cwd=trabajo, timeout_seconds=1, prompt="")
    )
    transcurrido = (datetime.now(UTC) - inicio).total_seconds()

    assert resultado.timed_out is True
    assert resultado.exit_code is None
    # Se mató al vencer el plazo, no se esperó a que terminara solo.
    assert transcurrido < 20


def test_el_home_del_agente_no_es_el_del_usuario(tmp_path: Path) -> None:
    """Ahí viven ~/.ssh y ~/.config."""
    ejecutor = ClaudeCodeExecutor(
        path="/usr/local/bin:/usr/bin:/bin",
        home=tmp_path / "agent-home",
        config_dir=tmp_path / "agent-home" / ".claude",
    )
    entorno = ejecutor._build_env()  # noqa: SLF001

    assert entorno["HOME"] != os.path.expanduser("~")
    assert entorno["CLAUDE_CONFIG_DIR"].startswith(entorno["HOME"])


# --- El modelo lanzado sale de la plantilla de equipo (ADR 0018/0021) --------
#
# El panel de Equipo es lo que un administrador ve y edita; lo que se lanza debe
# ser eso, no el `preferred_agents` del proyecto — que queda solo como respaldo
# cuando la plantilla no declara el rol o su proveedor no es el del adaptador.


class _RosterFijo(TeamRoster):
    """Plantilla de equipo de mentira: un miembro fijo por rol."""

    def __init__(self, miembros: dict[AgentRole, TeamMember]) -> None:
        self._miembros = miembros

    def members(self) -> tuple[TeamMember, ...]:
        return tuple(self._miembros.values())

    def member(self, role: AgentRole) -> TeamMember | None:
        return self._miembros.get(role)

    def reassign(self, role: AgentRole, *, provider: str, model: str) -> TeamMember:
        raise NotImplementedError


def _miembro(role: AgentRole, provider: str, model: str) -> TeamMember:
    return TeamMember(
        role=role,
        name=role.value,
        description="",
        provider=provider,
        model=model,
        execution="claude_code_adapter",
        provider_locked=False,
    )


def _lanzar_con_roster(
    roster: TeamRoster,
    *,
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    ejecutor: EjecutorFalso,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
) -> RunClaudeAgent:
    return RunClaudeAgent(
        catalogo_temporal,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        agent_run_registry,
        ejecutor,
        bloqueo,
        planificador,
        LocalWorkspaceChangeInspector(),
        binary_path=BINARIO,
        timeout_seconds=900,
        max_budget_usd=5.0,
        team_roster=roster,
    )


def test_el_modelo_lanzado_es_el_de_la_plantilla_de_equipo(
    preparada: tuple[Execution, str],
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    ejecutor: EjecutorFalso,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
) -> None:
    """El panel dice 'modelo-del-panel'; preferred_agents dice MODELO. Manda el panel."""
    ejecucion, huella = preparada
    roster = _RosterFijo({rol: _miembro(rol, "anthropic", "modelo-del-panel") for rol in AgentRole})
    lanzar = _lanzar_con_roster(
        roster,
        catalogo_temporal=catalogo_temporal,
        execution_registry=execution_registry,
        workspace_registry=workspace_registry,
        workspace_git=workspace_git,
        agent_run_registry=agent_run_registry,
        ejecutor=ejecutor,
        bloqueo=bloqueo,
        planificador=planificador,
    )

    record = lanzar.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.model == "modelo-del-panel"
    assert "modelo-del-panel" in ejecutor.ultima.argv


def test_un_rol_con_proveedor_sin_adaptador_cae_a_preferred_agents(
    preparada: tuple[Execution, str],
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    ejecutor: EjecutorFalso,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
) -> None:
    """Un rol asignado en el panel a un proveedor que el adaptador no sabe
    lanzar (p. ej. qa→kimi) no rompe: se usa el respaldo del proyecto."""
    ejecucion, huella = preparada
    roster = _RosterFijo({rol: _miembro(rol, "kimi", "kimi-k2.5") for rol in AgentRole})
    lanzar = _lanzar_con_roster(
        roster,
        catalogo_temporal=catalogo_temporal,
        execution_registry=execution_registry,
        workspace_registry=workspace_registry,
        workspace_git=workspace_git,
        agent_run_registry=agent_run_registry,
        ejecutor=ejecutor,
        bloqueo=bloqueo,
        planificador=planificador,
    )

    record = lanzar.execute(
        execution_id=ejecucion.record.execution_id.value,
        agent_run_request_id=PETICION,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )

    assert record.model == MODELO
