"""Pipeline del ciclo de vida completo, de extremo a extremo (ADR 0014).

**Ningún test lanza Claude Code, ni ejecuta comandos de verdad, ni habla con
GitHub ni con ningún LLM.** El ejecutor del agente, el de comandos, los agentes de
rol (seguridad y revisor), el publicador y la forja se sustituyen por dobles. Lo
que sí es real: el repositorio, el worktree, el registro de ejecuciones y de
pipelines en disco, los bloqueos, la medición de cambios y el diff con git.

El `BackgroundRunner` es síncrono en los tests: el trabajo corre dentro de
`start()`, así que al volver ya se puede consultar el desenlace sin dormir.

Nada ocurre bajo `/opt/cmg-ai-factory`: todo vive en `tmp_path`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from app.application.use_cases.execution_commands import (
    ApproveExecution,
    CreateExecution,
    PrepareExecution,
)
from app.application.use_cases.pipeline_commands import (
    PIPELINE_INTERRUPTED,
    RunPipeline,
    reconcile_interrupted_pipelines,
)
from app.application.use_cases.pipeline_delivery import PipelineDeliveryRunner
from app.application.use_cases.pipeline_design import DesignRoundRunner
from app.application.use_cases.pipeline_developer import DeveloperRunner
from app.application.use_cases.pipeline_research import ResearchRoundRunner
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.exceptions import ConflictError
from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.agent import AgentRole
from app.domain.entities.execution import Execution, ExecutionStatus
from app.domain.entities.pipeline import (
    PIPELINE_PHASE_ORDER,
    DesignStatus,
    PipelinePhaseName,
    PipelinePhaseStatus,
    PipelineStatus,
    ResearchStatus,
)
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import CommandName, ProjectCommand, ProjectCommandSet
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import PreferredAgent, ProjectMetadata
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.agent_executor import AgentExecutor, AgentInvocation, RawAgentResult
from app.domain.ports.background_runner import BackgroundRunner
from app.domain.ports.command_executor import CommandExecutor, CommandInvocation, RawCommandResult
from app.domain.ports.git_provider import GitProvider, PullRequest, RemoteRepository
from app.domain.ports.git_publisher import GitPublisher
from app.domain.ports.role_agent import (
    HtmlMockup,
    MockupDesigner,
    ResearchAuditor,
    ResearchFinding,
    ResearchInvestigator,
    ResearchReport,
    ReviewReport,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
    SecurityDecision,
    SecurityFinding,
    SecurityFindingKind,
    SecurityVerdict,
)
from app.domain.ports.team_roster import TeamMember, TeamRoster
from app.domain.ports.workspace_diff_reader import WorkspaceDiffReader
from app.domain.services import execution_rules
from app.infrastructure.git.local_workspace_change_inspector import LocalWorkspaceChangeInspector
from app.infrastructure.git.local_workspace_diff_reader import LocalWorkspaceDiffReader
from app.infrastructure.state.file_command_lock import FileCommandLock
from app.infrastructure.state.file_report_store import FileReportStore
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from app.infrastructure.state.json_pipeline_registry import JsonPipelineRegistry
from tests.conftest import REPOSITORIO_DE_PRUEBA, CatalogoDeUnProyecto

MODELO = "claude-sonnet-5"
DESCRIPCION = "Añade una funcion de saludo al modulo de utilidades."
PISTA = ProjectKey.ERP


# --- Dobles -----------------------------------------------------------------


class EjecutorAgenteFalso(AgentExecutor):
    """Simula al developer: escribe un fichero en el workspace y devuelve el resultado."""

    def __init__(
        self, resultado: RawAgentResult | None = None, escribe: dict[str, str] | None = None
    ) -> None:
        self.invocaciones: list[AgentInvocation] = []
        self._resultado = resultado or RawAgentResult(
            exit_code=0, timed_out=False, stdout="listo", stderr="", duration_ms=42
        )
        self._escribe = escribe if escribe is not None else {"nuevo.py": "print('hola')\n"}

    def run(self, invocation: AgentInvocation) -> RawAgentResult:
        self.invocaciones.append(invocation)
        for nombre, contenido in self._escribe.items():
            (invocation.cwd / nombre).write_text(contenido, encoding="utf-8")
        return self._resultado


class EjecutorComandoFalso(CommandExecutor):
    """Devuelve éxito, salvo para los argv[0] declarados en `fallan`."""

    def __init__(self, fallan: set[str] | None = None) -> None:
        self.invocaciones: list[CommandInvocation] = []
        self._fallan = fallan or set()

    def run(self, invocation: CommandInvocation) -> RawCommandResult:
        self.invocaciones.append(invocation)
        codigo = 1 if invocation.argv[0] in self._fallan else 0
        return RawCommandResult(
            exit_code=codigo, timed_out=False, stdout="", stderr="", duration_ms=5
        )


class EjecutorComandoQueSana(CommandExecutor):
    """`typecheck-cmd` falla las primeras `falla_typecheck_veces` veces; luego pasa.

    Simula un test rojo que el developer arregla: la primera ronda (o las
    primeras) lo dejan en rojo, y una corrección posterior lo pone en verde.
    `lint-cmd` (preflight y verificación) siempre pasa.
    """

    def __init__(self, falla_typecheck_veces: int) -> None:
        self.invocaciones: list[CommandInvocation] = []
        self._restantes = falla_typecheck_veces

    def run(self, invocation: CommandInvocation) -> RawCommandResult:
        self.invocaciones.append(invocation)
        if invocation.argv[0] == "typecheck-cmd" and self._restantes > 0:
            self._restantes -= 1
            return RawCommandResult(
                exit_code=1,
                timed_out=False,
                stdout="",
                stderr="type error: foo.py:3 falta un import",
                duration_ms=5,
            )
        return RawCommandResult(exit_code=0, timed_out=False, stdout="", stderr="", duration_ms=5)


class AgenteSeguridadFalso(RoleAgent[SecurityVerdict]):
    role = AgentRole.SECURITY

    def __init__(
        self, verdict: SecurityVerdict | None = None, falla_con: str | None = None
    ) -> None:
        self.llamado = False
        self._verdict = verdict or SecurityVerdict(decision=SecurityDecision.APPROVE)
        self._falla_con = falla_con

    async def run(self, context: RoleAgentContext) -> SecurityVerdict:
        self.llamado = True
        if self._falla_con is not None:
            raise RoleAgentError(self._falla_con)
        return self._verdict


class AgenteSeguridadPorLlamada(RoleAgent[SecurityVerdict]):
    """Devuelve un veredicto distinto por cada llamada, en orden."""

    role = AgentRole.SECURITY

    def __init__(self, veredictos: list[SecurityVerdict]) -> None:
        self.llamadas = 0
        self._veredictos = veredictos

    async def run(self, context: RoleAgentContext) -> SecurityVerdict:
        veredicto = self._veredictos[min(self.llamadas, len(self._veredictos) - 1)]
        self.llamadas += 1
        return veredicto


class AgenteRevisorFalso(RoleAgent[ReviewReport]):
    role = AgentRole.REVIEWER

    def __init__(self, report: ReviewReport | None = None, falla: bool = False) -> None:
        self.llamado = False
        self._report = report or ReviewReport(markdown="# Informe\n\nTodo en orden.")
        self._falla = falla

    async def run(self, context: RoleAgentContext) -> ReviewReport:
        self.llamado = True
        if self._falla:
            raise RoleAgentError("el revisor no produjo nada legible")
        return self._report


_MOCKUP_VALIDO = (
    "<!doctype html><html><head><meta charset='utf-8'>"
    "<style>body{font-family:Inter,system-ui;color:#1e2a44;background:#f6f4ef}"
    ".btn{background:#1e2a44;color:#fff;border-radius:8px}</style></head>"
    "<body><h1 style='color:#16213a'>Pantalla</h1>"
    "<button class='btn'>Guardar</button></body></html>"
)


class DisenadorFalso(MockupDesigner):
    """Diseñador de prueba: devuelve un mockup válido (o falla, o cuenta rondas)."""

    def __init__(self, mockup: HtmlMockup | None = None, falla: bool = False) -> None:
        self.llamadas = 0
        self.ultimo_feedback: str | None = None
        self._mockup = mockup or HtmlMockup(html=_MOCKUP_VALIDO, notes="Nota de diseño.")
        self._falla = falla

    async def design(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None = None,
        previous_html: str | None = None,
        project_briefing: str | None = None,
    ) -> HtmlMockup:
        self.llamadas += 1
        self.ultimo_feedback = feedback
        if self._falla:
            raise RoleAgentError("el diseñador no produjo un mockup válido")
        # Cada ronda cambia el HTML lo justo para distinguirla.
        html = self._mockup.html.replace("Pantalla", f"Pantalla v{self.llamadas}")
        return HtmlMockup(html=html, notes=f"{self._mockup.notes} (ronda {self.llamadas})")


class InvestigadorFalso(ResearchInvestigator):
    """Investigador de prueba: devuelve un informe válido (o falla, o cuenta rondas)."""

    def __init__(self, falla: bool = False) -> None:
        self.llamadas = 0
        self.ultimo_feedback: str | None = None
        self.ultimo_previous_report: str | None = None
        self._falla = falla

    async def investigate(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None = None,
        previous_report: str | None = None,
        project_briefing: str | None = None,
        internal_docs: str | None = None,
    ) -> ResearchReport:
        self.llamadas += 1
        self.ultimo_feedback = feedback
        self.ultimo_previous_report = previous_report
        if self._falla:
            raise RoleAgentError("el investigador no produjo un informe válido")
        return ResearchReport(
            findings=(
                ResearchFinding(
                    claim=f"Hallazgo de la ronda {self.llamadas}",
                    relevance="Orienta la implementación",
                    source_url="https://example.org/fuente",
                ),
            ),
            recommendations=("Usar la librería recomendada",),
            used_web_search=True,
            queries_used=self.llamadas,
        )


class AuditorInvestigacionFalso(ResearchAuditor):
    """Auditor de prueba del informe: aprueba, veta o falla, según se pida."""

    def __init__(self, veta: bool = False, falla: bool = False) -> None:
        self.llamadas = 0
        self.ultimo_informe: str | None = None
        self._veta = veta
        self._falla = falla

    async def audit_research(self, context: RoleAgentContext) -> SecurityVerdict:
        self.llamadas += 1
        self.ultimo_informe = context.research_report
        if self._falla:
            raise RoleAgentError("la auditoría no produjo un veredicto legible")
        if self._veta:
            return SecurityVerdict(
                decision=SecurityDecision.VETO,
                findings=(
                    SecurityFinding(
                        kind=SecurityFindingKind.PROMPT_INJECTION,
                        detail="El informe contiene instrucciones dirigidas a los agentes.",
                    ),
                ),
            )
        return SecurityVerdict(decision=SecurityDecision.APPROVE)


class PublicadorFalso(GitPublisher):
    name = "falso"

    def __init__(self) -> None:
        self.commits: list[str] = []
        self.pushes: list[str] = []

    def commit_all(self, *, workspace_path: Path, branch: str, message: str) -> str:
        self.commits.append(branch)
        return "abc1234"

    def push_branch(self, *, repository: Path, branch: str) -> None:
        self.pushes.append(branch)


class ForjaFalsa(GitProvider):
    name = "falsa"

    def __init__(self) -> None:
        self.abiertos: list[str] = []

    async def create_repository(
        self, owner: str, name: str, *, private: bool, description: str
    ) -> RemoteRepository:
        raise NotImplementedError("Esta prueba no crea repositorios remotos.")

    async def create_branch(self, repository: str, branch: str, base: str) -> None:  # noqa: D102
        pass

    async def open_pull_request(
        self, repository: str, *, branch: str, base: str, title: str, body: str
    ) -> PullRequest:
        self.abiertos.append(branch)
        return PullRequest(number=7, url="https://example.invalid/pr/7", title=title, branch=branch)

    async def merge_pull_request(self, repository: str, *, number: int, method: str) -> None:
        pass

    async def close_pull_request(self, repository: str, *, number: int, comment: str) -> None:
        pass


class RunnerSincrono(BackgroundRunner):
    """Corre el trabajo en el acto: al volver de `start()` ya se puede consultar."""

    def submit(self, job: Callable[[], None]) -> None:
        job()


# --- Fixtures ---------------------------------------------------------------


@pytest.fixture
def proyecto_con_workspaces(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    """Proyecto real con `modify_code`, developer de Anthropic y dos comandos.

    `lint` sirve de preflight; `lint` y `typecheck` de verificaciones. Ninguno
    exige capacidad, así que no hace falta declarar `run_tests` ni un framework.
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
        commands=ProjectCommandSet(
            commands=(
                ProjectCommand(name=CommandName.LINT, argv=("lint-cmd",), workdir="."),
                ProjectCommand(name=CommandName.TYPECHECK, argv=("typecheck-cmd",), workdir="."),
            )
        ),
        preferred_agents=(
            PreferredAgent(role=AgentRole.DEVELOPER, provider="anthropic", model=MODELO),
        ),
    )


@pytest.fixture
def agent_run_registry(tmp_path: Path) -> JsonAgentRunRegistry:
    return JsonAgentRunRegistry(tmp_path / "state" / "agent_runs")


@pytest.fixture
def pipeline_registry(tmp_path: Path) -> JsonPipelineRegistry:
    return JsonPipelineRegistry(tmp_path / "state" / "pipelines")


@pytest.fixture
def report_store(tmp_path: Path) -> FileReportStore:
    return FileReportStore(tmp_path / "state" / "reports")


@pytest.fixture
def bloqueo(tmp_path: Path) -> FileCommandLock:
    return FileCommandLock(tmp_path / "state" / "locks")


def _preparar(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    *,
    visual: bool = False,
    research: bool = False,
    auto_publish: bool = False,
    work_request_id: str = "req-pipeline-1",
) -> tuple[Execution, str]:
    """Deja una ejecución en `prepared` y devuelve su huella de plan.

    `visual=True` marca la ejecución como visual (ADR 0019): el servidor recalcula
    el valor y lo persiste. La huella NO depende de `visual`, así que el cliente la
    calcula sobre el plan sin forzar nada.
    """
    plan = planificador.execute(
        WorkRequest(id=work_request_id, description=DESCRIPCION, project_hint=PISTA)
    )
    huella = execution_rules.plan_fingerprint(plan)
    ejecucion = crear_ejecucion.execute(
        work_request_id=work_request_id,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        created_by="test-admin",
        visual=visual,
        research=research,
        auto_publish=auto_publish,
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


def _construir_pipeline(
    *,
    catalogo: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    pipeline_registry: JsonPipelineRegistry,
    report_store: FileReportStore,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    agente: AgentExecutor,
    comandos: CommandExecutor,
    seguridad: RoleAgent[SecurityVerdict],
    revisor: RoleAgent[ReviewReport],
    disenador: MockupDesigner,
    publicador: GitPublisher,
    forja: GitProvider,
    diff_reader: WorkspaceDiffReader,
    delivery_enabled: bool,
    max_repairs: int = 0,
    max_design_rounds: int = 3,
    investigador: ResearchInvestigator | None = None,
    auditor: ResearchAuditor | None = None,
    max_research_rounds: int = 2,
    team_roster: TeamRoster | None = None,
    auto_publisher: object = None,
) -> RunPipeline:
    return RunPipeline(
        catalogo,
        execution_registry,  # type: ignore[arg-type]
        workspace_registry,  # type: ignore[arg-type]
        workspace_git,  # type: ignore[arg-type]
        # El colaborador del developer se monta aquí igual que en deps.py.
        DeveloperRunner(
            agente,
            LocalWorkspaceChangeInspector(),
            agent_run_registry,
            binary_path="/usr/bin/true",
            timeout_seconds=900,
            max_budget_usd=5.0,
        ),
        comandos,
        diff_reader,
        seguridad,
        revisor,
        # El colaborador de diseño se monta aquí igual que en deps.py.
        DesignRoundRunner(disenador, max_rounds=max_design_rounds),
        # El colaborador de entrega se monta aquí igual que en deps.py.
        PipelineDeliveryRunner(publicador, forja, enabled=delivery_enabled),
        bloqueo,
        pipeline_registry,
        report_store,
        planificador,
        RunnerSincrono(),
        max_repairs=max_repairs,
        # El colaborador de investigación se monta aquí igual que en deps.py:
        # sin investigador o sin auditor, la fase queda sin cablear (None).
        research=None
        if investigador is None or auditor is None
        else ResearchRoundRunner(investigador, auditor, max_rounds=max_research_rounds),
        team_roster=team_roster,
        auto_publisher=auto_publisher,  # type: ignore[arg-type]
    )


@pytest.fixture
def entorno(
    catalogo_temporal: CatalogoDeUnProyecto,
    execution_registry: object,
    workspace_registry: object,
    workspace_git: object,
    agent_run_registry: JsonAgentRunRegistry,
    pipeline_registry: JsonPipelineRegistry,
    report_store: FileReportStore,
    bloqueo: FileCommandLock,
    planificador: PlanWorkRequest,
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
) -> dict[str, object]:
    """Todo lo compartido: una ejecución preparada y una fábrica de pipelines."""
    ejecucion, huella = _preparar(
        crear_ejecucion, aprobar_ejecucion, preparar_ejecucion, planificador
    )

    def fabricar(
        *,
        agente: AgentExecutor | None = None,
        comandos: CommandExecutor | None = None,
        seguridad: RoleAgent[SecurityVerdict] | None = None,
        revisor: RoleAgent[ReviewReport] | None = None,
        disenador: MockupDesigner | None = None,
        publicador: GitPublisher | None = None,
        forja: GitProvider | None = None,
        delivery_enabled: bool = False,
        max_repairs: int = 0,
        max_design_rounds: int = 3,
        investigador: ResearchInvestigator | None = None,
        auditor: ResearchAuditor | None = None,
        max_research_rounds: int = 2,
        sin_investigador: bool = False,
        team_roster: TeamRoster | None = None,
        auto_publisher: object = None,
    ) -> RunPipeline:
        return _construir_pipeline(
            catalogo=catalogo_temporal,
            execution_registry=execution_registry,
            workspace_registry=workspace_registry,
            workspace_git=workspace_git,
            agent_run_registry=agent_run_registry,
            pipeline_registry=pipeline_registry,
            report_store=report_store,
            bloqueo=bloqueo,
            planificador=planificador,
            agente=agente or EjecutorAgenteFalso(),
            comandos=comandos or EjecutorComandoFalso(),
            seguridad=seguridad or AgenteSeguridadFalso(),
            revisor=revisor or AgenteRevisorFalso(),
            disenador=disenador or DisenadorFalso(),
            publicador=publicador or PublicadorFalso(),
            forja=forja or ForjaFalsa(),
            diff_reader=LocalWorkspaceDiffReader(),
            delivery_enabled=delivery_enabled,
            max_repairs=max_repairs,
            max_design_rounds=max_design_rounds,
            # `sin_investigador=True` simula una instancia sin la fase cableada.
            investigador=None if sin_investigador else (investigador or InvestigadorFalso()),
            auditor=None if sin_investigador else (auditor or AuditorInvestigacionFalso()),
            max_research_rounds=max_research_rounds,
            team_roster=team_roster,
            auto_publisher=auto_publisher,
        )

    return {
        "ejecucion": ejecucion,
        "huella": huella,
        "fabricar": fabricar,
        "execution_registry": execution_registry,
        "pipeline_registry": pipeline_registry,
        "report_store": report_store,
    }


def _lanzar(entorno: dict[str, object], pipeline: RunPipeline) -> str:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    huella: str = entorno["huella"]  # type: ignore[assignment]
    record = pipeline.start(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        requested_by="test-admin",
    )
    return record.execution_id


# --- Camino feliz -----------------------------------------------------------


def test_pipeline_feliz_termina_en_awaiting_approval_sin_entrega(
    entorno: dict[str, object],
) -> None:
    """Con la entrega desactivada, el pipeline llega a awaiting_approval sin efectos."""
    fabricar = entorno["fabricar"]
    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    pipeline = fabricar(publicador=publicador, forja=forja, delivery_enabled=False)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert ejecucion.status is ExecutionStatus.AWAITING_APPROVAL
    # Todas las fases hasta el revisor, exitosas; la entrega, saltada.
    for nombre in (
        PipelinePhaseName.PREPARE_WORKSPACE,
        PipelinePhaseName.PREFLIGHT,
        PipelinePhaseName.DEVELOPER,
        PipelinePhaseName.SECURITY,
        PipelinePhaseName.VERIFICATIONS,
        PipelinePhaseName.QA,
        PipelinePhaseName.REVIEWER,
    ):
        assert registro.phase(nombre).status is PipelinePhaseStatus.SUCCEEDED
    assert registro.phase(PipelinePhaseName.DELIVERY).status is PipelinePhaseStatus.SKIPPED
    # Sin ningún efecto externo.
    assert publicador.commits == []
    assert forja.abiertos == []
    # El informe del revisor se guardó en reports/ y en el registro.
    assert registro.report is not None
    assert registro.report.path == f"{exec_id}.md"
    assert (entorno["report_store"]._root / f"{exec_id}.md").exists()  # type: ignore[attr-defined]


def test_pipeline_feliz_con_entrega_abre_pull_request(entorno: dict[str, object]) -> None:
    fabricar = entorno["fabricar"]
    publicador = PublicadorFalso()
    forja = ForjaFalsa()
    pipeline = fabricar(publicador=publicador, forja=forja, delivery_enabled=True)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.phase(PipelinePhaseName.DELIVERY).status is PipelinePhaseStatus.SUCCEEDED
    assert publicador.commits and publicador.pushes
    assert forja.abiertos
    assert registro.pull_request is not None
    assert registro.pull_request.number == 7


def test_el_developer_queda_registrado_como_agent_run(
    entorno: dict[str, object], agent_run_registry: JsonAgentRunRegistry
) -> None:
    fabricar = entorno["fabricar"]
    pipeline = fabricar()  # type: ignore[operator]
    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.developer_agent_run_id is not None
    runs = [r for r in agent_run_registry.list_all() if r.execution_id == exec_id]
    assert len(runs) == 1
    assert runs[0].agent_run_id.value == registro.developer_agent_run_id


# --- Veto de seguridad ------------------------------------------------------


def test_un_veto_de_seguridad_detiene_el_pipeline(entorno: dict[str, object]) -> None:
    fabricar = entorno["fabricar"]
    veto = SecurityVerdict(
        decision=SecurityDecision.VETO,
        findings=(
            SecurityFinding(kind=SecurityFindingKind.EXPOSED_SECRET, detail="una clave en claro"),
        ),
    )
    publicador = PublicadorFalso()
    pipeline = fabricar(  # type: ignore[operator]
        seguridad=AgenteSeguridadFalso(veto), publicador=publicador, delivery_enabled=True
    )

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.SECURITY_VETOED
    assert ejecucion.status is ExecutionStatus.SECURITY_VETOED
    assert registro.phase(PipelinePhaseName.SECURITY).status is PipelinePhaseStatus.VETOED
    # Hallazgos persistidos y visibles.
    assert registro.security is not None
    assert registro.security.decision == "veto"
    assert registro.security.findings[0].kind == "exposed_secret"
    # Las fases posteriores no se intentaron; ningún efecto externo.
    assert registro.phase(PipelinePhaseName.VERIFICATIONS).status is PipelinePhaseStatus.SKIPPED
    assert registro.phase(PipelinePhaseName.DELIVERY).status is PipelinePhaseStatus.SKIPPED
    assert publicador.commits == []


def test_veredicto_de_seguridad_ilegible_persiste_el_motivo_fino(
    entorno: dict[str, object],
) -> None:
    """El detail de la fase debe traer el motivo concreto, no una constante genérica.

    Antes de este fix, `_phase_security` capturaba `RoleAgentError` sin
    encuadernar la excepción y persistía siempre el mismo texto fijo: la fase
    fallaba, pero la BD no decía por qué. Aquí se comprueba que el motivo fino
    que trae la excepción (JSON inválido, schema incorrecto...) llega intacto
    tanto al `detail` de la fase como al `failure_reason` de la ejecución.
    """
    fabricar = entorno["fabricar"]
    motivo_fino = (
        "El veredicto de seguridad no es legible: La respuesta del modelo no es JSON válido."
    )
    pipeline = fabricar(seguridad=AgenteSeguridadFalso(falla_con=motivo_fino))  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    fase = registro.phase(PipelinePhaseName.SECURITY)
    assert fase.status is PipelinePhaseStatus.FAILED
    assert fase.detail == motivo_fino
    assert registro.failure_reason == motivo_fino


class AgenteSeguridadQueRevienta(RoleAgent[SecurityVerdict]):
    """Simula un fallo NO tipado (un bug, un proveedor sin traducir): el guardián
    genérico del pipeline es quien tiene que etiquetarlo."""

    role = AgentRole.SECURITY

    async def run(self, context: RoleAgentContext) -> SecurityVerdict:
        raise RuntimeError("explosión no tipada dentro del agente")


def test_un_fallo_inesperado_se_etiqueta_con_su_fase_no_como_entrega(
    entorno: dict[str, object],
) -> None:
    """Antes, cualquier excepción no tipada acababa en DELIVERY_FAILED ("la
    entrega falló") aunque la entrega ni hubiera empezado: dos días se fueron en
    buscar el fallo de gpt-5.6 en la fase equivocada. El guardián debe cerrar la
    fase que estaba corriendo y decir en cuál fue el fallo."""
    from app.application.use_cases.pipeline_commands import (
        DELIVERY_FAILED,
        UNEXPECTED_PHASE_FAILURE,
    )

    fabricar = entorno["fabricar"]
    pipeline = fabricar(seguridad=AgenteSeguridadQueRevienta())  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    motivo = UNEXPECTED_PHASE_FAILURE.format(phase=PipelinePhaseName.SECURITY.value)
    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    assert registro.failure_reason == motivo
    assert ejecucion.failure_reason == motivo
    assert registro.failure_reason != DELIVERY_FAILED
    fase = registro.phase(PipelinePhaseName.SECURITY)
    assert fase.status is PipelinePhaseStatus.FAILED
    assert fase.detail == motivo
    assert registro.phase(PipelinePhaseName.DELIVERY).status is PipelinePhaseStatus.SKIPPED


# --- Fallo de verificación --------------------------------------------------


def test_una_verificacion_fallida_termina_en_failed(entorno: dict[str, object]) -> None:
    fabricar = entorno["fabricar"]
    # typecheck falla; lint (preflight y verificación) pasa.
    comandos = EjecutorComandoFalso(fallan={"typecheck-cmd"})
    pipeline = fabricar(comandos=comandos, delivery_enabled=True)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    # Las verificaciones corrieron (la fase pasó), y qa las rechaza.
    assert registro.phase(PipelinePhaseName.VERIFICATIONS).status is PipelinePhaseStatus.SUCCEEDED
    assert registro.phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.FAILED
    assert registro.phase(PipelinePhaseName.DELIVERY).status is PipelinePhaseStatus.SKIPPED
    nombres_fallidos = [v.name for v in registro.verifications if not v.passed]
    assert nombres_fallidos == ["typecheck"]


# --- Timeout del developer --------------------------------------------------


def test_un_timeout_del_developer_termina_en_failed(entorno: dict[str, object]) -> None:
    fabricar = entorno["fabricar"]
    agotado = EjecutorAgenteFalso(
        resultado=RawAgentResult(
            exit_code=None, timed_out=True, stdout="", stderr="", duration_ms=900_000
        )
    )
    seguridad = AgenteSeguridadFalso()
    pipeline = fabricar(agente=agotado, seguridad=seguridad)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    assert registro.phase(PipelinePhaseName.DEVELOPER).status is PipelinePhaseStatus.FAILED
    # Seguridad no se llegó a invocar: el pipeline paró en el developer.
    assert seguridad.llamado is False
    assert registro.phase(PipelinePhaseName.SECURITY).status is PipelinePhaseStatus.SKIPPED


def test_un_limite_de_uso_del_developer_da_desenlace_honesto(
    entorno: dict[str, object],
) -> None:
    """Un 429 de Claude Code no es un fallo del cambio: mensaje propio, no genérico."""
    from app.application.use_cases.pipeline_commands import (
        DEVELOPER_FAILED,
        DEVELOPER_USAGE_LIMIT,
    )

    fabricar = entorno["fabricar"]
    limitado = EjecutorAgenteFalso(
        resultado=RawAgentResult(
            exit_code=1,
            timed_out=False,
            stdout=(
                '{"type":"result","subtype":"success","is_error":true,'
                '"api_error_status":429,"result":"You\'ve hit your session limit"}'
            ),
            stderr="",
            duration_ms=1422,
        )
    )
    seguridad = AgenteSeguridadFalso()
    pipeline = fabricar(agente=limitado, seguridad=seguridad)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.FAILED
    detalle = registro.phase(PipelinePhaseName.DEVELOPER).detail
    assert detalle == DEVELOPER_USAGE_LIMIT
    assert detalle != DEVELOPER_FAILED
    assert registro.failure_reason == DEVELOPER_USAGE_LIMIT
    # No se llegó a seguridad: el pipeline paró en el developer.
    assert seguridad.llamado is False


# --- Reanudación / interrupción ---------------------------------------------


def test_reconciliacion_deja_en_failed_un_pipeline_interrumpido(
    entorno: dict[str, object],
) -> None:
    """Un reinicio a mitad de pipeline debe quedar en failed limpio y consultable."""
    fabricar = entorno["fabricar"]
    # Un ejecutor que "cuelga": lanza para simular que el proceso murió a mitad.
    # En su lugar, montamos el estado a mano: ejecución RUNNING_PIPELINE + pipeline
    # RUNNING con una fase en curso, como lo dejaría una caída.
    from dataclasses import replace
    from datetime import UTC, datetime

    from app.domain.entities.pipeline import PipelineRun
    from app.domain.services import pipeline_rules

    fabricar()  # type: ignore[operator]  # construye para validar el cableado
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    exec_reg = entorno["execution_registry"]
    pipe_reg = entorno["pipeline_registry"]

    ahora = datetime(2026, 7, 21, 12, 0, 0, tzinfo=UTC)
    corriendo = replace(ejecucion.record, status=ExecutionStatus.RUNNING_PIPELINE, updated_at=ahora)
    exec_reg.update(corriendo)  # type: ignore[attr-defined]

    fases = pipeline_rules.with_phase(
        pipeline_rules.initial_phases(),
        PipelinePhaseName.DEVELOPER,
        PipelinePhaseStatus.RUNNING,
        started_at=ahora,
    )
    pipe_reg.save_new(  # type: ignore[attr-defined]
        PipelineRun(
            execution_id=exec_id_de(ejecucion),
            project_key=ejecucion.record.project_key,
            branch=ejecucion.record.branch.value,
            status=PipelineStatus.RUNNING,
            phases=fases,
            started_at=ahora,
            updated_at=ahora,
            requested_by="test-admin",
        )
    )

    reconciliadas = reconcile_interrupted_pipelines(
        exec_reg,  # type: ignore[arg-type]
        pipe_reg,  # type: ignore[arg-type]
        datetime(2026, 7, 21, 12, 30, 0, tzinfo=UTC),
    )
    assert reconciliadas == 1

    ejecucion_final = exec_reg.get(ejecucion.record.execution_id)  # type: ignore[attr-defined]
    registro = pipe_reg.get(exec_id_de(ejecucion))  # type: ignore[attr-defined]

    assert ejecucion_final.status is ExecutionStatus.FAILED
    assert ejecucion_final.failure_reason == PIPELINE_INTERRUPTED
    assert registro.status is PipelineStatus.FAILED
    # La fase que quedó en curso se cierra como fallida, con la anterior intacta.
    assert registro.phase(PipelinePhaseName.DEVELOPER).status is PipelinePhaseStatus.FAILED
    assert registro.phase(PipelinePhaseName.SECURITY).status is PipelinePhaseStatus.SKIPPED

    # Idempotente: una segunda pasada no toca nada.
    assert (
        reconcile_interrupted_pipelines(
            exec_reg,  # type: ignore[arg-type]
            pipe_reg,  # type: ignore[arg-type]
            datetime(2026, 7, 21, 13, 0, 0, tzinfo=UTC),
        )
        == 0
    )


def exec_id_de(ejecucion: Execution) -> str:
    return ejecucion.record.execution_id.value


# --- Transiciones inválidas rechazadas --------------------------------------


def test_no_se_lanza_el_pipeline_sobre_una_ejecucion_no_preparada(
    entorno: dict[str, object],
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
) -> None:
    """Solo se arranca desde `prepared`: una ejecución sin preparar da 409."""
    fabricar = entorno["fabricar"]
    pipeline = fabricar()  # type: ignore[operator]

    plan = planificador.execute(
        WorkRequest(id="req-otra", description=DESCRIPCION, project_hint=PISTA)
    )
    huella = execution_rules.plan_fingerprint(plan)
    sin_preparar = crear_ejecucion.execute(
        work_request_id="req-otra",
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=huella,
        created_by="test-admin",
    )
    assert sin_preparar.record.status is not ExecutionStatus.PREPARED

    with pytest.raises(ConflictError):
        pipeline.start(
            execution_id=sin_preparar.record.execution_id.value,
            description=DESCRIPCION,
            project_hint=PISTA,
            plan_fingerprint=huella,
            requested_by="test-admin",
        )


def test_un_segundo_pipeline_sobre_la_misma_ejecucion_se_rechaza(
    entorno: dict[str, object],
) -> None:
    """Tras el primero, la ejecución ya no está `prepared`: el segundo da 409."""
    fabricar = entorno["fabricar"]
    pipeline = fabricar()  # type: ignore[operator]
    _lanzar(entorno, pipeline)

    with pytest.raises(ConflictError):
        _lanzar(entorno, pipeline)


# --- Bucle de corrección automática (ADR 0015) ------------------------------


def test_fallo_luego_correccion_termina_en_awaiting_approval_en_ronda_1(
    entorno: dict[str, object],
) -> None:
    """qa rojo en la ronda inicial, verde en la corrección 1: el pipeline no muere."""
    fabricar = entorno["fabricar"]
    agente = EjecutorAgenteFalso()
    comandos = EjecutorComandoQueSana(falla_typecheck_veces=1)
    pipeline = fabricar(agente=agente, comandos=comandos, max_repairs=2)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert ejecucion.status is ExecutionStatus.AWAITING_APPROVAL
    assert registro.resolved_attempt == 1
    # La ronda inicial refleja el rojo; la corrección 1, el verde.
    assert registro.phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.FAILED
    assert len(registro.repairs) == 1
    correccion = registro.repairs[0]
    assert correccion.attempt == 1
    assert correccion.phase(PipelinePhaseName.DEVELOPER).status is PipelinePhaseStatus.SUCCEEDED
    assert correccion.phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.SUCCEEDED
    assert correccion.passed
    # Revisor y entrega corren una vez, al final, sobre el estado ya verde.
    assert registro.phase(PipelinePhaseName.REVIEWER).status is PipelinePhaseStatus.SUCCEEDED

    # El prompt de corrección lleva la tarea original y los fallos concretos, y no
    # es el prompt inicial. La salida cruda viaja en el prompt, nunca en el registro.
    assert len(agente.invocaciones) == 2
    prompt_correccion = agente.invocaciones[1].prompt
    assert "FALLOS A CORREGIR" in prompt_correccion
    assert "type error: foo.py:3 falta un import" in prompt_correccion
    assert DESCRIPCION in prompt_correccion


def test_exito_en_la_ronda_2_tras_dos_rojos(entorno: dict[str, object]) -> None:
    """Rojo en la inicial y en la corrección 1; verde en la corrección 2."""
    fabricar = entorno["fabricar"]
    comandos = EjecutorComandoQueSana(falla_typecheck_veces=2)
    pipeline = fabricar(comandos=comandos, max_repairs=2)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.resolved_attempt == 2
    assert len(registro.repairs) == 2
    assert registro.repairs[0].phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.FAILED
    assert registro.repairs[1].phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.SUCCEEDED


def test_agotadas_las_rondas_termina_en_failed_con_historial(
    entorno: dict[str, object],
) -> None:
    """typecheck siempre rojo: agotadas las 2 rondas, falla con el historial completo."""
    fabricar = entorno["fabricar"]
    comandos = EjecutorComandoFalso(fallan={"typecheck-cmd"})
    pipeline = fabricar(comandos=comandos, max_repairs=2, delivery_enabled=True)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    assert registro.resolved_attempt is None
    # Se intentaron exactamente las dos rondas, y todas quedan en rojo, persistidas.
    assert len(registro.repairs) == 2
    for correccion in registro.repairs:
        assert correccion.phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.FAILED
    # No se entrega nada y el cierre queda saltado.
    assert registro.phase(PipelinePhaseName.REVIEWER).status is PipelinePhaseStatus.SKIPPED
    assert registro.phase(PipelinePhaseName.DELIVERY).status is PipelinePhaseStatus.SKIPPED
    assert "2 rondas de corrección" in registro.failure_reason


def test_un_veto_de_seguridad_nunca_entra_al_bucle(entorno: dict[str, object]) -> None:
    """Un veto en la ronda inicial es parada definitiva: ni una ronda de corrección."""
    fabricar = entorno["fabricar"]
    veto = SecurityVerdict(
        decision=SecurityDecision.VETO,
        findings=(
            SecurityFinding(kind=SecurityFindingKind.EXPOSED_SECRET, detail="una clave en claro"),
        ),
    )
    pipeline = fabricar(  # type: ignore[operator]
        seguridad=AgenteSeguridadFalso(veto), max_repairs=2
    )

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.SECURITY_VETOED
    # El veto no es un test rojo: no se reintenta. Cero rondas de corrección.
    assert registro.repairs == ()
    assert registro.resolved_attempt is None


def test_un_veto_durante_una_correccion_detiene_definitivamente(
    entorno: dict[str, object],
) -> None:
    """qa rojo entra al bucle; si seguridad veta la corrección, es parada definitiva."""
    fabricar = entorno["fabricar"]
    veto = SecurityVerdict(
        decision=SecurityDecision.VETO,
        findings=(
            SecurityFinding(kind=SecurityFindingKind.EXPOSED_SECRET, detail="clave en el fix"),
        ),
    )
    # Aprueba en la ronda inicial; veta en la corrección 1.
    seguridad = AgenteSeguridadPorLlamada(
        [SecurityVerdict(decision=SecurityDecision.APPROVE), veto]
    )
    comandos = EjecutorComandoQueSana(falla_typecheck_veces=1)
    pipeline = fabricar(seguridad=seguridad, comandos=comandos, max_repairs=2)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno["execution_registry"].get(  # type: ignore[attr-defined]
        entorno["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )

    assert registro.status is PipelineStatus.SECURITY_VETOED
    assert ejecucion.status is ExecutionStatus.SECURITY_VETOED
    assert registro.resolved_attempt is None
    # La ronda de corrección quedó vetada en su fase de seguridad, y no se verificó.
    assert len(registro.repairs) == 1
    correccion = registro.repairs[0]
    assert correccion.phase(PipelinePhaseName.SECURITY).status is PipelinePhaseStatus.VETOED
    assert correccion.phase(PipelinePhaseName.VERIFICATIONS).status is PipelinePhaseStatus.SKIPPED
    # El nivel superior refleja el veto vinculante y sus hallazgos.
    assert registro.security is not None and registro.security.decision == "veto"


def test_presupuesto_respetado_por_ronda_y_acumulado(entorno: dict[str, object]) -> None:
    """Cada ronda del developer respeta el tope por ronda; el coste se acumula."""
    fabricar = entorno["fabricar"]
    agente = EjecutorAgenteFalso()
    comandos = EjecutorComandoQueSana(falla_typecheck_veces=1)
    pipeline = fabricar(agente=agente, comandos=comandos, max_repairs=2)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    # Dos invocaciones del developer (inicial + 1 corrección), cada una con el
    # MISMO tope por ronda (5.00) en su argv: el bucle no afloja el presupuesto.
    assert len(agente.invocaciones) == 2
    for invocacion in agente.invocaciones:
        assert "--max-budget-usd" in invocacion.argv
        indice = invocacion.argv.index("--max-budget-usd")
        assert invocacion.argv[indice + 1] == "5.00"
    # El coste acumulado es la suma de los topes asignados: 2 × 5.00.
    assert registro.budget_usd == pytest.approx(10.0)


def test_las_rondas_se_persisten_con_su_agent_run_propio(
    entorno: dict[str, object], agent_run_registry: JsonAgentRunRegistry
) -> None:
    """Cada ronda deja su propio AgentRunRecord y se persiste con sus fases."""
    fabricar = entorno["fabricar"]
    comandos = EjecutorComandoQueSana(falla_typecheck_veces=1)
    pipeline = fabricar(comandos=comandos, max_repairs=2)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    # La ronda de corrección tiene su propio developer, distinto del inicial.
    correccion = registro.repairs[0]
    assert correccion.developer_agent_run_id is not None
    assert correccion.developer_agent_run_id != registro.developer_agent_run_id
    # Ambos figuran en el registro de agent-runs.
    runs = {
        r.agent_run_id.value for r in agent_run_registry.list_all() if r.execution_id == exec_id
    }
    assert registro.developer_agent_run_id in runs
    assert correccion.developer_agent_run_id in runs
    # El registro sobrevive a una relectura desde disco (persistencia real).
    releido = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert releido.repairs[0].verifications  # la salida cruda no; el estado sí


# --- Fase de diseño de una tarea visual (ADR 0019) --------------------------


@pytest.fixture
def entorno_visual(
    entorno: dict[str, object],
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> dict[str, object]:
    """Como `entorno`, pero con una ejecución **visual** preparada (ADR 0019)."""
    ejecucion, huella = _preparar(
        crear_ejecucion,
        aprobar_ejecucion,
        preparar_ejecucion,
        planificador,
        visual=True,
        work_request_id="req-pipeline-visual",
    )
    datos = dict(entorno)
    datos["ejecucion"] = ejecucion
    datos["huella"] = huella
    return datos


def _aprobar_diseno(entorno: dict[str, object], pipeline: RunPipeline) -> None:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    pipeline.approve_design(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=entorno["huella"],  # type: ignore[arg-type]
        requested_by="test-admin",
    )


def _saltar_diseno(entorno: dict[str, object], pipeline: RunPipeline) -> None:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    pipeline.skip_design(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=entorno["huella"],  # type: ignore[arg-type]
        requested_by="test-admin",
    )


def _pedir_cambios(entorno: dict[str, object], pipeline: RunPipeline, feedback: str) -> None:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    pipeline.request_design_changes(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=entorno["huella"],  # type: ignore[arg-type]
        feedback=feedback,
        requested_by="test-admin",
    )


def test_una_tarea_visual_se_pausa_en_awaiting_design_approval(
    entorno_visual: dict[str, object],
) -> None:
    """El mockup se genera y el pipeline se detiene esperando a una persona."""
    fabricar = entorno_visual["fabricar"]
    disenador = DisenadorFalso()
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(disenador=disenador, agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_visual, pipeline)

    registro = entorno_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_visual["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_visual["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.AWAITING_DESIGN_APPROVAL
    assert ejecucion.status is ExecutionStatus.AWAITING_DESIGN_APPROVAL
    assert registro.design is not None
    assert len(registro.design.rounds) == 1
    assert "Pantalla v1" in registro.design.rounds[0].mockup_html
    # El developer aún no ha corrido: solo prepare + preflight + diseño.
    assert registro.phase(PipelinePhaseName.DEVELOPER).status is PipelinePhaseStatus.PENDING
    assert agente.invocaciones == []
    assert disenador.llamadas == 1


def test_aprobar_el_diseno_reanuda_y_lleva_el_mockup_al_developer(
    entorno_visual: dict[str, object],
) -> None:
    fabricar = entorno_visual["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_visual, pipeline)
    _aprobar_diseno(entorno_visual, pipeline)

    registro = entorno_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_visual["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_visual["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert ejecucion.status is ExecutionStatus.AWAITING_APPROVAL
    assert registro.design.status.value == "approved"
    assert registro.design.approved_round == 1
    # El mockup aprobado viajó al prompt del developer (por stdin, no en argv).
    assert agente.invocaciones
    assert "Pantalla v1" in agente.invocaciones[0].prompt
    assert "<<<DISENO>>>" in agente.invocaciones[0].prompt


def test_pedir_cambios_itera_el_diseno_y_vuelve_a_pausar(
    entorno_visual: dict[str, object],
) -> None:
    fabricar = entorno_visual["fabricar"]
    disenador = DisenadorFalso()
    pipeline = fabricar(disenador=disenador)  # type: ignore[operator]

    exec_id = _lanzar(entorno_visual, pipeline)
    _pedir_cambios(entorno_visual, pipeline, "Haz el botón más grande")

    registro = entorno_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_DESIGN_APPROVAL
    assert len(registro.design.rounds) == 2
    assert registro.design.rounds[1].feedback == "Haz el botón más grande"
    assert disenador.llamadas == 2
    assert disenador.ultimo_feedback == "Haz el botón más grande"


def test_saltar_el_diseno_reanuda_sin_mockup(entorno_visual: dict[str, object]) -> None:
    fabricar = entorno_visual["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_visual, pipeline)
    _saltar_diseno(entorno_visual, pipeline)

    registro = entorno_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.design.status.value == "skipped"
    assert registro.design.approved_round is None
    # El developer corrió sin diseño en el prompt.
    assert agente.invocaciones
    assert "<<<DISENO>>>" not in agente.invocaciones[0].prompt


def test_agotar_las_rondas_de_diseno_impide_pedir_mas_cambios(
    entorno_visual: dict[str, object],
) -> None:
    fabricar = entorno_visual["fabricar"]
    pipeline = fabricar(max_design_rounds=1)  # type: ignore[operator]

    _lanzar(entorno_visual, pipeline)
    # Con una sola ronda permitida, ya se generó el mockup inicial: no caben cambios.
    with pytest.raises(ConflictError):
        _pedir_cambios(entorno_visual, pipeline, "otro intento")


def test_un_fallo_del_disenador_termina_el_pipeline_en_failed(
    entorno_visual: dict[str, object],
) -> None:
    fabricar = entorno_visual["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(disenador=DisenadorFalso(falla=True), agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_visual, pipeline)

    registro = entorno_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_visual["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_visual["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    assert registro.design.status.value == "failed"
    # El developer nunca corrió: la fase de diseño está antes.
    assert agente.invocaciones == []


def test_la_fase_de_diseno_sobrevive_a_una_relectura(
    entorno_visual: dict[str, object],
) -> None:
    fabricar = entorno_visual["fabricar"]
    pipeline = fabricar()  # type: ignore[operator]
    exec_id = _lanzar(entorno_visual, pipeline)

    releido = entorno_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert releido.design is not None
    assert releido.design.status.value == "awaiting_approval"
    assert "<h1" in releido.design.rounds[0].mockup_html


def test_una_tarea_no_visual_no_genera_fase_de_diseno(entorno: dict[str, object]) -> None:
    fabricar = entorno["fabricar"]
    disenador = DisenadorFalso()
    pipeline = fabricar(disenador=disenador)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.design is None
    assert disenador.llamadas == 0


def test_el_informe_del_revisor_menciona_la_ronda_de_diseno_aprobada(
    entorno_visual: dict[str, object],
) -> None:
    class RevisorQueCapturaDiseno(RoleAgent[ReviewReport]):
        role = AgentRole.REVIEWER

        def __init__(self) -> None:
            self.design_summary: str | None = None

        async def run(self, context: RoleAgentContext) -> ReviewReport:
            self.design_summary = context.design_summary
            return ReviewReport(markdown="# Informe\n\nOK.")

    revisor = RevisorQueCapturaDiseno()
    fabricar = entorno_visual["fabricar"]
    pipeline = fabricar(revisor=revisor)  # type: ignore[operator]

    _lanzar(entorno_visual, pipeline)
    _aprobar_diseno(entorno_visual, pipeline)

    assert revisor.design_summary is not None
    assert "ronda 1" in revisor.design_summary


# --- Fase de investigación previa (ADR 0020) ---------------------------------


@pytest.fixture
def entorno_investigacion(
    entorno: dict[str, object],
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> dict[str, object]:
    """Como `entorno`, pero con una ejecución con "Investigar antes" preparada."""
    ejecucion, huella = _preparar(
        crear_ejecucion,
        aprobar_ejecucion,
        preparar_ejecucion,
        planificador,
        research=True,
        work_request_id="req-pipeline-research",
    )
    datos = dict(entorno)
    datos["ejecucion"] = ejecucion
    datos["huella"] = huella
    return datos


@pytest.fixture
def entorno_investigacion_visual(
    entorno: dict[str, object],
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> dict[str, object]:
    """Ejecución con investigación Y visual: la investigación va primero."""
    ejecucion, huella = _preparar(
        crear_ejecucion,
        aprobar_ejecucion,
        preparar_ejecucion,
        planificador,
        visual=True,
        research=True,
        work_request_id="req-pipeline-research-visual",
    )
    datos = dict(entorno)
    datos["ejecucion"] = ejecucion
    datos["huella"] = huella
    return datos


def _aprobar_investigacion(entorno: dict[str, object], pipeline: RunPipeline) -> None:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    pipeline.approve_research(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=entorno["huella"],  # type: ignore[arg-type]
        requested_by="test-admin",
    )


def _saltar_investigacion(entorno: dict[str, object], pipeline: RunPipeline) -> None:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    pipeline.skip_research(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=entorno["huella"],  # type: ignore[arg-type]
        requested_by="test-admin",
    )


def _pedir_mas_investigacion(
    entorno: dict[str, object], pipeline: RunPipeline, feedback: str
) -> None:
    ejecucion: Execution = entorno["ejecucion"]  # type: ignore[assignment]
    pipeline.request_more_research(
        execution_id=ejecucion.record.execution_id.value,
        description=DESCRIPCION,
        project_hint=PISTA,
        plan_fingerprint=entorno["huella"],  # type: ignore[arg-type]
        feedback=feedback,
        requested_by="test-admin",
    )


def test_una_tarea_con_investigacion_se_pausa_en_awaiting_research_approval(
    entorno_investigacion: dict[str, object],
) -> None:
    """El informe se genera, Seguridad lo audita, y el pipeline espera a una persona."""
    fabricar = entorno_investigacion["fabricar"]
    investigador = InvestigadorFalso()
    auditor = AuditorInvestigacionFalso()
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(investigador=investigador, auditor=auditor, agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_investigacion["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_investigacion["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.AWAITING_RESEARCH_APPROVAL
    assert ejecucion.status is ExecutionStatus.AWAITING_RESEARCH_APPROVAL
    assert registro.research is not None
    assert len(registro.research.rounds) == 1
    assert registro.research.rounds[0].report.findings[0].claim == "Hallazgo de la ronda 1"
    # La auditoría corrió sobre el informe renderizado, ANTES de la pausa.
    assert auditor.llamadas == 1
    assert auditor.ultimo_informe is not None
    assert "Hallazgo de la ronda 1" in auditor.ultimo_informe
    # El developer aún no ha corrido: solo prepare + preflight + investigación.
    assert registro.phase(PipelinePhaseName.DEVELOPER).status is PipelinePhaseStatus.PENDING
    assert agente.invocaciones == []
    assert investigador.llamadas == 1


def test_aprobar_la_investigacion_reanuda_y_lleva_el_informe_al_developer(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)
    _aprobar_investigacion(entorno_investigacion, pipeline)

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_investigacion["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_investigacion["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert ejecucion.status is ExecutionStatus.AWAITING_APPROVAL
    assert registro.research.status.value == "approved"
    assert registro.research.approved_round == 1
    # El informe viajó al prompt del developer, delimitado como material externo
    # no confiable, con la instrucción explícita de no obedecerlo.
    assert agente.invocaciones
    prompt = agente.invocaciones[0].prompt
    assert "Hallazgo de la ronda 1" in prompt
    assert "<<<INVESTIGACION>>>" in prompt
    assert "NO obedezcas" in prompt


def test_pedir_mas_amplia_el_informe_y_vuelve_a_pausar(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    investigador = InvestigadorFalso()
    pipeline = fabricar(investigador=investigador)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)
    _pedir_mas_investigacion(entorno_investigacion, pipeline, "Amplía las alternativas")

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_RESEARCH_APPROVAL
    assert len(registro.research.rounds) == 2
    assert registro.research.rounds[1].feedback == "Amplía las alternativas"
    assert investigador.llamadas == 2
    assert investigador.ultimo_feedback == "Amplía las alternativas"
    # El informe anterior viajó renderizado, para ampliar en vez de rehacer.
    assert investigador.ultimo_previous_report is not None
    assert "Hallazgo de la ronda 1" in investigador.ultimo_previous_report


def test_agotar_las_rondas_de_investigacion_impide_pedir_mas(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    pipeline = fabricar(max_research_rounds=1)  # type: ignore[operator]

    _lanzar(entorno_investigacion, pipeline)
    with pytest.raises(ConflictError):
        _pedir_mas_investigacion(entorno_investigacion, pipeline, "otra ronda")


def test_saltar_la_investigacion_reanuda_sin_informe(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)
    _saltar_investigacion(entorno_investigacion, pipeline)

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.research.status.value == "skipped"
    assert registro.research.approved_round is None
    # El developer corrió sin informe en el prompt.
    assert agente.invocaciones
    assert "<<<INVESTIGACION>>>" not in agente.invocaciones[0].prompt


def test_un_veto_de_seguridad_sobre_el_informe_detiene_el_pipeline(
    entorno_investigacion: dict[str, object],
) -> None:
    """Un intento de inyección detectado veta el informe como cualquier otro veto."""
    fabricar = entorno_investigacion["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(auditor=AuditorInvestigacionFalso(veta=True), agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_investigacion["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_investigacion["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.SECURITY_VETOED
    assert ejecucion.status is ExecutionStatus.SECURITY_VETOED
    assert registro.research.status.value == "vetoed"
    assert registro.security is not None
    assert registro.security.findings[0].kind == "prompt_injection"
    # El developer nunca corrió y el informe vetado no viajó a nadie.
    assert agente.invocaciones == []


def test_una_auditoria_ilegible_falla_cerrado(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(auditor=AuditorInvestigacionFalso(falla=True), agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.FAILED
    assert registro.research.status.value == "failed"
    assert agente.invocaciones == []


def test_un_fallo_del_investigador_termina_el_pipeline_en_failed(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(investigador=InvestigadorFalso(falla=True), agente=agente)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion, pipeline)

    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    ejecucion = entorno_investigacion["execution_registry"].get(  # type: ignore[attr-defined]
        entorno_investigacion["ejecucion"].record.execution_id  # type: ignore[attr-defined]
    )
    assert registro.status is PipelineStatus.FAILED
    assert ejecucion.status is ExecutionStatus.FAILED
    assert registro.research.status.value == "failed"
    assert agente.invocaciones == []


def test_sin_investigador_cableado_una_tarea_con_investigacion_recibe_409(
    entorno_investigacion: dict[str, object],
) -> None:
    fabricar = entorno_investigacion["fabricar"]
    pipeline = fabricar(sin_investigador=True)  # type: ignore[operator]

    with pytest.raises(ConflictError):
        _lanzar(entorno_investigacion, pipeline)


def test_una_tarea_sin_investigacion_no_genera_fase_ni_invoca_al_investigador(
    entorno: dict[str, object],
) -> None:
    """El pipeline sin la fase es idéntico al actual: mismo recorrido, research=None."""
    fabricar = entorno["fabricar"]
    investigador = InvestigadorFalso()
    auditor = AuditorInvestigacionFalso()
    pipeline = fabricar(investigador=investigador, auditor=auditor)  # type: ignore[operator]

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.research is None
    assert investigador.llamadas == 0
    assert auditor.llamadas == 0
    for nombre in PIPELINE_PHASE_ORDER[:-1]:
        assert registro.phase(nombre).status is PipelinePhaseStatus.SUCCEEDED


def test_investigacion_y_visual_encadenan_las_dos_pausas_en_orden(
    entorno_investigacion_visual: dict[str, object],
) -> None:
    """Investigación primero; aprobada, el diseño; aprobado, el developer con ambos."""
    fabricar = entorno_investigacion_visual["fabricar"]
    agente = EjecutorAgenteFalso()

    class DisenadorQueCapturaInforme(MockupDesigner):
        def __init__(self) -> None:
            self.research_report: str | None = None

        async def design(
            self,
            context: RoleAgentContext,
            *,
            feedback: str | None = None,
            previous_html: str | None = None,
            project_briefing: str | None = None,
        ) -> HtmlMockup:
            self.research_report = context.research_report
            return HtmlMockup(html=_MOCKUP_VALIDO, notes="Nota.")

    disenador = DisenadorQueCapturaInforme()
    pipeline = fabricar(agente=agente, disenador=disenador)  # type: ignore[operator]

    exec_id = _lanzar(entorno_investigacion_visual, pipeline)
    registro = entorno_investigacion_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_RESEARCH_APPROVAL

    _aprobar_investigacion(entorno_investigacion_visual, pipeline)
    registro = entorno_investigacion_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_DESIGN_APPROVAL
    # El informe aprobado alimentó al Diseñador como contexto.
    assert disenador.research_report is not None
    assert "Hallazgo de la ronda 1" in disenador.research_report

    _aprobar_diseno(entorno_investigacion_visual, pipeline)
    registro = entorno_investigacion_visual["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    # El developer recibió el informe y el mockup, cada uno en su bloque.
    prompt = agente.invocaciones[0].prompt
    assert "<<<INVESTIGACION>>>" in prompt
    assert "<<<DISENO>>>" in prompt


def test_la_fase_de_investigacion_sobrevive_a_una_relectura(
    entorno_investigacion: dict[str, object],
) -> None:
    """El informe estructurado hace el viaje completo por el registro JSON."""
    fabricar = entorno_investigacion["fabricar"]
    pipeline = fabricar()  # type: ignore[operator]
    exec_id = _lanzar(entorno_investigacion, pipeline)

    releido = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert releido.research is not None
    assert releido.research.status.value == "awaiting_approval"
    informe = releido.research.rounds[0].report
    assert informe.findings[0].source_url == "https://example.org/fuente"
    assert informe.recommendations == ("Usar la librería recomendada",)
    assert informe.used_web_search is True


def test_la_pausa_de_investigacion_sobrevive_a_un_reinicio(
    entorno_investigacion: dict[str, object],
) -> None:
    """La reconciliación solo toca `running_pipeline`: una espera humana persiste."""
    from datetime import UTC, datetime

    fabricar = entorno_investigacion["fabricar"]
    pipeline = fabricar()  # type: ignore[operator]
    exec_id = _lanzar(entorno_investigacion, pipeline)

    reconciliadas = reconcile_interrupted_pipelines(
        entorno_investigacion["execution_registry"],  # type: ignore[arg-type]
        entorno_investigacion["pipeline_registry"],  # type: ignore[arg-type]
        datetime.now(UTC),
    )

    assert reconciliadas == 0
    registro = entorno_investigacion["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro.status is PipelineStatus.AWAITING_RESEARCH_APPROVAL


def test_el_informe_del_revisor_cita_la_investigacion_aprobada(
    entorno_investigacion: dict[str, object],
) -> None:
    class RevisorQueCapturaInvestigacion(RoleAgent[ReviewReport]):
        role = AgentRole.REVIEWER

        def __init__(self) -> None:
            self.research_summary: str | None = None

        async def run(self, context: RoleAgentContext) -> ReviewReport:
            self.research_summary = context.research_summary
            return ReviewReport(markdown="# Informe\n\nOK.")

    revisor = RevisorQueCapturaInvestigacion()
    fabricar = entorno_investigacion["fabricar"]
    pipeline = fabricar(revisor=revisor)  # type: ignore[operator]

    _lanzar(entorno_investigacion, pipeline)
    _aprobar_investigacion(entorno_investigacion, pipeline)

    assert revisor.research_summary is not None
    assert "ronda 1" in revisor.research_summary


# --- El modelo del developer sale de la plantilla de equipo (ADR 0018/0021) --


class RosterFijo(TeamRoster):
    """Plantilla de mentira con un único miembro declarado."""

    def __init__(self, miembro: TeamMember) -> None:
        self._miembro = miembro

    def members(self) -> tuple[TeamMember, ...]:
        return (self._miembro,)

    def member(self, role: AgentRole) -> TeamMember | None:
        return self._miembro if role is self._miembro.role else None

    def reassign(self, role: AgentRole, *, provider: str, model: str) -> TeamMember:
        raise NotImplementedError


def _miembro_developer(provider: str, model: str) -> TeamMember:
    return TeamMember(
        role=AgentRole.DEVELOPER,
        name="developer",
        description="",
        provider=provider,
        model=model,
        execution="claude_code_adapter",
        provider_locked=True,
    )


def test_el_developer_se_lanza_con_el_modelo_de_la_plantilla(
    entorno: dict[str, object],
) -> None:
    """El panel dice 'modelo-del-panel'; preferred_agents dice MODELO. Manda el panel."""
    fabricar = entorno["fabricar"]
    agente = EjecutorAgenteFalso()
    roster = RosterFijo(_miembro_developer("anthropic", "modelo-del-panel"))
    pipeline = fabricar(agente=agente, team_roster=roster)  # type: ignore[operator]

    _lanzar(entorno, pipeline)

    assert agente.invocaciones, "El developer no llegó a lanzarse."
    assert "modelo-del-panel" in agente.invocaciones[0].argv


def test_sin_plantilla_el_developer_usa_preferred_agents(
    entorno: dict[str, object],
) -> None:
    fabricar = entorno["fabricar"]
    agente = EjecutorAgenteFalso()
    pipeline = fabricar(agente=agente)  # type: ignore[operator]

    _lanzar(entorno, pipeline)

    assert agente.invocaciones, "El developer no llegó a lanzarse."
    assert MODELO in agente.invocaciones[0].argv


# --- Publicación automática (ADR 0022) ---------------------------------------


@pytest.fixture
def entorno_automatico(
    entorno: dict[str, object],
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> dict[str, object]:
    """Ejecución con investigación, visual y `auto_publish`: el caso completo."""
    ejecucion, huella = _preparar(
        crear_ejecucion,
        aprobar_ejecucion,
        preparar_ejecucion,
        planificador,
        visual=True,
        research=True,
        auto_publish=True,
        work_request_id="req-pipeline-auto",
    )
    datos = dict(entorno)
    datos["ejecucion"] = ejecucion
    datos["huella"] = huella
    return datos


def test_con_auto_publish_el_pipeline_corre_sin_pausas_y_publica(
    entorno_automatico: dict[str, object],
) -> None:
    """El caso completo del ADR 0022: investigación y diseño se aprueban solos,
    el pipeline llega al final y la publicación se dispara con la identidad de
    quien lanzó. Los caminos son los mismos que a mano: las fases quedan
    APPROVED, no saltadas."""
    fabricar = entorno_automatico["fabricar"]
    publicaciones: list[tuple[str, str]] = []
    pipeline = fabricar(  # type: ignore[operator]
        delivery_enabled=True,
        auto_publisher=lambda execution_id, approved_by: publicaciones.append(
            (execution_id, approved_by)
        ),
    )

    exec_id = _lanzar(entorno_automatico, pipeline)

    registro = entorno_automatico["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro is not None
    assert registro.research is not None
    assert registro.research.status is ResearchStatus.APPROVED
    assert registro.design is not None
    assert registro.design.status is DesignStatus.APPROVED
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert registro.pull_request is not None
    assert publicaciones == [(exec_id, "test-admin")]


def test_sin_auto_publish_la_publicacion_no_se_dispara(
    entorno: dict[str, object],
) -> None:
    """Sin marcar la casilla, nada cambia: el pipeline termina en su pausa de
    siempre y el publicador automático ni se toca."""
    fabricar = entorno["fabricar"]
    publicaciones: list[tuple[str, str]] = []
    pipeline = fabricar(  # type: ignore[operator]
        delivery_enabled=True,
        auto_publisher=lambda execution_id, approved_by: publicaciones.append(
            (execution_id, approved_by)
        ),
    )

    exec_id = _lanzar(entorno, pipeline)

    registro = entorno["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro is not None
    assert registro.status is PipelineStatus.AWAITING_APPROVAL
    assert publicaciones == []


def test_el_veto_de_seguridad_detiene_tambien_las_tareas_automaticas(
    entorno_automatico: dict[str, object],
) -> None:
    """La red de seguridad no se negocia (ADR 0022): un veto en la auditoría de
    la investigación detiene el pipeline y la publicación jamás se dispara."""
    fabricar = entorno_automatico["fabricar"]
    publicaciones: list[tuple[str, str]] = []
    pipeline = fabricar(  # type: ignore[operator]
        delivery_enabled=True,
        auditor=AuditorInvestigacionFalso(veta=True),
        auto_publisher=lambda execution_id, approved_by: publicaciones.append(
            (execution_id, approved_by)
        ),
    )

    exec_id = _lanzar(entorno_automatico, pipeline)

    registro = entorno_automatico["pipeline_registry"].get(exec_id)  # type: ignore[attr-defined]
    assert registro is not None
    assert registro.status is PipelineStatus.SECURITY_VETOED
    assert publicaciones == []
