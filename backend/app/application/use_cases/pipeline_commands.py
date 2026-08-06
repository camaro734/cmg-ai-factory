"""Caso de uso RunPipeline: el ciclo de vida completo de una ejecución (ADR 0014).

Encadena, sobre una ejecución **preparada**, las fases del flujo obligatorio de
`AGENTS.md`: preparar → preflight → developer → seguridad → verificaciones → qa →
revisor → entrega, y termina en `awaiting_approval`. Corre **en segundo plano**
con el mismo patrón que el lanzamiento del agente (ADR 0010, fase 1 de ejecuciones
en background): el `POST` devuelve el registro en cuanto nace, y las fases se
consultan después. Nada de peticiones HTTP abiertas durante los quince minutos
del developer.

**Orquesta al nivel de ejecutores y servicios de dominio, no de los casos de uso
con bloqueo.** El pipeline sostiene el bloqueo de la ejecución y el global durante
todo su recorrido (como `RunClaudeAgent.start`), y además mueve la ejecución a
`running_pipeline`: dos defensas que impiden que un comando, un agente o una
entrega se solapen sobre el mismo workspace. Por eso no reentra en `RunCommand`,
`RunClaudeAgent` ni `PublishExecution` —que volverían a tomar el mismo bloqueo—:
reutiliza los **servicios de dominio** que ellos usan (`agent_target`,
`command_target`, `verification_rules`, `preparation_rules`, `delivery_rules`,
`output_safety`…), donde vive toda la lógica sensible, no la fija de nuevo.

Reglas duras (ADR 0014):

- Un **veto de seguridad** detiene el pipeline: `security_vetoed`, con los
  hallazgos persistidos y visibles por API.
- Un **timeout del developer** termina el pipeline en `failed`.
- `awaiting_approval` es terminal para la máquina: solo una persona fusiona el
  Pull Request.
- Ningún agente de rol adquiere capacidades de escritura por participar: el
  pipeline solo los invoca (leen su contexto y devuelven datos), no les inyecta
  nada nuevo.
"""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import UTC, datetime

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.entities.agent_run import AgentRunRecord, AgentRunStatus
from app.domain.entities.command_run import CommandOutput, CommandRunStatus
from app.domain.entities.execution import ExecutionId, ExecutionRecord, ExecutionStatus
from app.domain.entities.pipeline import (
    TERMINAL_PIPELINE_STATUSES,
    DesignPhase,
    DesignRound,
    DesignStatus,
    PipelinePhaseName,
    PipelinePhaseStatus,
    PipelineRun,
    PipelineStatus,
    RepairRound,
    ReportArtifact,
    ResearchPhase,
    ResearchRound,
    ResearchStatus,
    SecurityFindingRecord,
    SecurityOutcome,
    VerificationRecord,
)
from app.domain.entities.project_command import CommandName
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.work_request import WorkRequest
from app.domain.entities.workspace import WorkspaceRecord, WorktreeEntry
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_executor import AgentExecutor, AgentInvocation
from app.domain.ports.agent_run_registry import AgentRunAlreadyExistsError, AgentRunRegistry
from app.domain.ports.background_runner import BackgroundRunner
from app.domain.ports.command_executor import CommandExecutor
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.git_provider import GitProvider
from app.domain.ports.git_publisher import GitPublisher, GitPublishError, is_publishable_branch
from app.domain.ports.pipeline_registry import PipelineAlreadyExistsError, PipelineRegistry
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.project_docs_reader import ProjectDocsReader
from app.domain.ports.report_store import ReportStore
from app.domain.ports.role_agent import (
    MockupDesigner,
    ResearchAuditor,
    ResearchInvestigator,
    ReviewReport,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
    SecurityDecision,
    SecurityVerdict,
    VerificationOutcome,
)
from app.domain.ports.team_roster import TeamRoster
from app.domain.ports.workspace_change_inspector import WorkspaceChangeInspector
from app.domain.ports.workspace_diff_reader import WorkspaceDiffReader
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.domain.services import (
    agent_prompt,
    agent_run_rules,
    agent_target,
    command_run_rules,
    command_target,
    delivery_rules,
    execution_rules,
    output_safety,
    pipeline_rules,
    preparation_rules,
    project_briefing,
    research_safety,
    verification_rules,
)

logger = get_logger(__name__)

#: Cuerpo asíncrono de una fase o tramo del pipeline, para `_guarded`.
_Body = Callable[[], Awaitable[None]]

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."

#: Clave del bloqueo global, la misma que usa el agente: no puede colisionar con
#: un `execution_id` (siempre empieza por `exec--`).
GLOBAL_LOCK_KEY = "agent--global"

NOT_PREPARED_MESSAGE = (
    "La ejecución no está en estado 'prepared': no hay un workspace donde correr "
    "el pipeline. Prepárala primero."
)

UNMANAGED_WORKSPACE_MESSAGE = (
    "El workspace de la ejecución no figura en el registro de la fábrica. No se "
    "lanza ningún pipeline sobre un workspace no gestionado."
)

NOT_A_WORKTREE_MESSAGE = (
    "El workspace no figura como worktree del repositorio; no se lanza el pipeline."
)

MISMATCH_MESSAGE = (
    "La descripción o la huella del plan no coinciden con las de la ejecución. "
    "No se ha lanzado ningún pipeline. Comprueba que ejecutas la misma tarea que "
    "se registró."
)

DUPLICATE_MESSAGE = (
    "Ya existe un pipeline para esa ejecución. Un resultado anterior no se "
    "sobrescribe: reintentar exige registrar la tarea de nuevo."
)

LOCKED_MESSAGE = (
    "Ya hay un comando, un agente o una entrega en curso para esa ejecución. No "
    "se lanza el pipeline ni se toca el bloqueo existente."
)

GLOBAL_LOCKED_MESSAGE = (
    "Ya hay un agente en curso en la fábrica. En esta versión solo puede haber "
    "uno a la vez: espera a que termine."
)

NO_MODEL_MESSAGE = (
    "El catálogo no declara un modelo de Anthropic para el rol 'developer'. No se "
    "lanza el pipeline."
)

BACKGROUND_NOT_CONFIGURED_MESSAGE = (
    "El lanzamiento en segundo plano no está configurado en esta instancia. "
    "Contacta con un administrador."
)

# --- Mensajes de desenlace (nuestros, seguros de mostrar) -------------------

PREFLIGHT_FAILED = "El preflight falló: la cadena de herramientas no responde en el workspace."
DEVELOPER_FAILED = "El developer terminó con error. Revisa la ejecución de agente."
DEVELOPER_USAGE_LIMIT = (
    "El developer no ha podido ejecutarse: se ha alcanzado el límite de uso de "
    "Claude Code (el proveedor respondió 429). No es un fallo del cambio ni del "
    "mockup: reintenta la tarea cuando la sesión se restablezca."
)
DEVELOPER_TIMED_OUT = "El developer superó el plazo máximo y se interrumpió."
DIFF_UNAVAILABLE = (
    "No se ha podido calcular el diff del workspace: seguridad no puede revisar a ciegas."
)
SECURITY_VETO = (
    "Seguridad ha vetado el cambio. El pipeline se detiene con los hallazgos registrados."
)
PREPARATION_FAILED = "Falló la preparación de dependencias antes de verificar."
QA_FAILED = "qa rechaza los resultados: alguna verificación no pasó."
REVIEWER_ERROR = "El revisor no ha producido un informe válido."
DELIVERY_APPROVAL_MISSING = (
    "La entrega exige aprobación humana previa que aún no consta; el pipeline se detiene."
)
DELIVERY_FAILED = "La entrega falló. No se ha fusionado nada."
UNEXPECTED_PHASE_FAILURE = (
    "Fallo inesperado del sistema en la fase '{phase}'. No se ha fusionado nada; "
    "el detalle está en los logs del backend."
)
UNEXPECTED_FAILURE = (
    "Fallo inesperado del sistema antes de completar el pipeline. No se ha "
    "fusionado nada; el detalle está en los logs del backend."
)
PIPELINE_INTERRUPTED = (
    "El pipeline se interrumpió (reinicio del backend). No se reanuda "
    "automáticamente: la ejecución queda en 'failed' con la última fase completada."
)
REPAIRS_EXHAUSTED = (
    "Agotadas las {n} rondas de corrección sin lograr que las verificaciones pasen. "
    "El pipeline se detiene con el historial completo de intentos."
)
DESIGN_FAILED = (
    "El diseñador no ha producido un mockup válido. El pipeline se detiene sin llegar al developer."
)

# --- Mensajes de la aprobación de diseño (ADR 0019) -------------------------

NOT_AWAITING_DESIGN_MESSAGE = (
    "La ejecución no está esperando la aprobación de un diseño. No se puede "
    "aprobar, iterar ni saltar el diseño ahora."
)
NO_DESIGN_MESSAGE = "No hay ningún mockup pendiente de aprobar para esa ejecución."
DESIGN_ROUNDS_EXHAUSTED_MESSAGE = (
    "Se han agotado las {n} rondas de diseño. Solo cabe aprobar el mockup actual o "
    "saltar el diseño."
)

# --- Mensajes de la fase de investigación (ADR 0020) ------------------------

RESEARCH_FAILED = (
    "El investigador no ha producido un informe válido. El pipeline se detiene "
    "sin llegar al developer."
)
RESEARCH_VETO = (
    "Seguridad ha vetado el informe de investigación. El pipeline se detiene con "
    "los hallazgos registrados."
)
RESEARCH_AUDIT_FAILED = (
    "Seguridad no ha podido auditar el informe de investigación: sin auditoría, "
    "el informe no entra al pipeline."
)
NOT_AWAITING_RESEARCH_MESSAGE = (
    "La ejecución no está esperando la aprobación de una investigación. No se "
    "puede aprobar, ampliar ni saltar la investigación ahora."
)
NO_RESEARCH_MESSAGE = "No hay ningún informe pendiente de aprobar para esa ejecución."
RESEARCH_ROUNDS_EXHAUSTED_MESSAGE = (
    "Se han agotado las {n} rondas de investigación. Solo cabe aprobar el informe "
    "actual o saltar la investigación."
)
RESEARCH_NOT_CONFIGURED_MESSAGE = (
    "La fase de investigación no está configurada en esta instancia. Contacta con un administrador."
)


class _Halt(Exception):  # noqa: N818 - control de flujo interno, no un error hacia fuera
    """Detiene el pipeline en un desenlace ya escrito en `record`.

    Control de flujo interno: cada fase que decide parar (fallo o veto) construye
    el registro terminal y lo lanza; `_run` lo captura, lo persiste y transiciona
    la ejecución. Nunca sale de este módulo.
    """

    def __init__(self, record: PipelineRun, execution_status: ExecutionStatus) -> None:
        self.record = record
        self.execution_status = execution_status
        super().__init__(record.failure_reason or record.status.value)


class _Prepared:
    """Todo lo decidido antes de lanzar nada: no toca disco de forma duradera."""

    def __init__(
        self,
        execution: ExecutionRecord,
        workspace: WorkspaceRecord,
        project: ProjectMetadata,
        worktree: WorktreeEntry,
        model: str,
        prompt: str,
        invocation: AgentInvocation,
        description: str,
        project_hint: ProjectKey | None,
    ) -> None:
        self.execution = execution
        self.workspace = workspace
        self.project = project
        self.worktree = worktree
        self.model = model
        self.prompt = prompt
        self.invocation = invocation
        self.description = description
        self.project_hint = project_hint


class RunPipeline:
    def __init__(
        self,
        catalog: ProjectCatalog,
        executions: ExecutionRegistry,
        workspaces: WorkspaceRegistry,
        git: WorkspaceGit,
        agent_executor: AgentExecutor,
        command_executor: CommandExecutor,
        change_inspector: WorkspaceChangeInspector,
        diff_reader: WorkspaceDiffReader,
        security_agent: RoleAgent[SecurityVerdict],
        reviewer_agent: RoleAgent[ReviewReport],
        designer_agent: MockupDesigner,
        publisher: GitPublisher,
        provider: GitProvider,
        lock: CommandLock,
        agent_runs: AgentRunRegistry,
        pipelines: PipelineRegistry,
        report_store: ReportStore,
        planner: PlanWorkRequest,
        background: BackgroundRunner,
        binary_path: str,
        agent_timeout_seconds: int,
        agent_max_budget_usd: float,
        *,
        delivery_enabled: bool,
        max_repairs: int = 0,
        max_design_rounds: int = 0,
        researcher_agent: ResearchInvestigator | None = None,
        research_auditor: ResearchAuditor | None = None,
        docs_reader: ProjectDocsReader | None = None,
        max_research_rounds: int = 0,
        # Plantilla de equipo (ADR 0018/0021): la fuente del modelo del
        # developer que se lanza, para que el panel no muestre una cosa y se
        # ejecute otra. Opcional con fallback a `preferred_agents`.
        team_roster: TeamRoster | None = None,
    ) -> None:
        self._catalog = catalog
        self._executions = executions
        self._workspaces = workspaces
        self._git = git
        self._agent_executor = agent_executor
        self._command_executor = command_executor
        self._change_inspector = change_inspector
        self._diff_reader = diff_reader
        self._security = security_agent
        self._reviewer = reviewer_agent
        self._designer = designer_agent
        self._publisher = publisher
        self._provider = provider
        self._lock = lock
        self._agent_runs = agent_runs
        self._pipelines = pipelines
        self._report_store = report_store
        self._planner = planner
        self._background = background
        self._binary_path = binary_path
        self._agent_timeout_seconds = agent_timeout_seconds
        self._agent_max_budget_usd = agent_max_budget_usd
        self._delivery_enabled = delivery_enabled
        self._max_repairs = max_repairs
        self._max_design_rounds = max_design_rounds
        # Fase de investigación (ADR 0020). Opcionales para que un despliegue (o
        # un test) sin investigación no tenga que cablearlos: una ejecución que SÍ
        # la pida sobre una instancia sin investigador responde 409, no un 500.
        self._researcher = researcher_agent
        self._research_auditor = research_auditor
        self._docs_reader = docs_reader
        self._max_research_rounds = max_research_rounds
        self._team_roster = team_roster

    # --- Lanzamiento en segundo plano ---------------------------------------

    def start(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        requested_by: str,
    ) -> PipelineRun:
        """Valida, arranca el pipeline en background y devuelve el registro `running`.

        Las comprobaciones y los dos bloqueos se toman aquí, de forma síncrona:
        dos lanzamientos simultáneos dan 409 sin arrancar nada. El registro nace en
        `running` y la ejecución pasa a `running_pipeline` **antes** de responder,
        así que si el proceso cayera acto seguido quedaría el rastro consultable y
        la reconciliación al arrancar lo dejaría en `failed` limpio.
        """
        prep = self._prepare(execution_id, description, project_hint, plan_fingerprint)

        # Una tarea con investigación (ADR 0020) exige el investigador y su
        # auditor cableados. Se comprueba aquí, en síncrono: 409 claro, no un
        # pipeline que nace para morir en background.
        if prep.execution.research and (self._researcher is None or self._research_auditor is None):
            raise ConflictError(RESEARCH_NOT_CONFIGURED_MESSAGE)

        exec_lock = self._acquire(prep.execution.execution_id.value, LOCKED_MESSAGE)
        try:
            global_lock = self._acquire(GLOBAL_LOCK_KEY, GLOBAL_LOCKED_MESSAGE)
        except ConflictError:
            exec_lock.__exit__(None, None, None)
            raise

        try:
            ahora = datetime.now(UTC)
            record = PipelineRun(
                execution_id=prep.execution.execution_id.value,
                project_key=prep.project.key,
                branch=prep.execution.branch.value,
                status=PipelineStatus.RUNNING,
                phases=pipeline_rules.initial_phases(),
                started_at=ahora,
                updated_at=ahora,
                requested_by=requested_by,
            )
            try:
                self._pipelines.save_new(record)
            except PipelineAlreadyExistsError as exc:
                raise ConflictError(DUPLICATE_MESSAGE) from exc

            corriendo = self._transition(
                prep.execution, ExecutionStatus.RUNNING_PIPELINE, reason=None
            )
        except BaseException:
            global_lock.__exit__(None, None, None)
            exec_lock.__exit__(None, None, None)
            raise

        # Tarea con investigación (ADR 0020): la ronda inicial genera el informe y
        # se detiene en `awaiting_research_approval`. Tarea visual (ADR 0019): el
        # mockup, y `awaiting_design_approval`. Con ambas, la investigación va
        # PRIMERO: el diseño llega al reanudarla. Una tarea sin fases aprobables
        # recorre el pipeline entero en este mismo trabajo (ADR 0014/0015).
        visual = prep.execution.visual
        research = prep.execution.research

        def job() -> None:
            import asyncio

            try:
                if research:
                    asyncio.run(self._run_research(prep, corriendo, record, requested_by))
                elif visual:
                    asyncio.run(self._run_design(prep, corriendo, record, requested_by))
                else:
                    asyncio.run(self._run(prep, corriendo, record, requested_by))
            finally:
                global_lock.__exit__(None, None, None)
                exec_lock.__exit__(None, None, None)

        logger.info(
            "pipeline_iniciado",
            execution_id=record.execution_id,
            project=prep.project.key.value,
            requested_by=requested_by,
            visual=visual,
            research=research,
        )
        self._background.submit(job)
        return record

    # --- Reanudación de la fase de investigación (ADR 0020) ------------------

    def approve_research(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        requested_by: str,
    ) -> PipelineRun:
        """Aprueba el informe actual y reanuda el pipeline (diseño o developer).

        El informe aprobado viaja como contexto: al Diseñador si la tarea es
        visual, y al Developer siempre, delimitado como material externo no
        confiable. Como `start`, valida y toma los bloqueos en síncrono.
        """
        record = self._require_awaiting_research(execution_id)
        assert record.research is not None
        aprobada = record.research.current_round
        if aprobada is None:
            raise ConflictError(NO_RESEARCH_MESSAGE)

        aprobado = replace(
            record.research,
            status=ResearchStatus.APPROVED,
            approved_round=aprobada.round,
            finished_at=datetime.now(UTC),
        )
        record = replace(record, research=aprobado, status=PipelineStatus.RUNNING)

        prep = self._prepare(
            execution_id,
            description,
            project_hint,
            plan_fingerprint,
            research_report=_approved_research_text(record),
            expected_status=ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
        )
        return self._resume_after_research(prep, record, requested_by, action="aprobada")

    def skip_research(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        requested_by: str,
    ) -> PipelineRun:
        """Salta la investigación y reanuda el pipeline sin informe."""
        record = self._require_awaiting_research(execution_id)
        assert record.research is not None

        saltada = replace(
            record.research, status=ResearchStatus.SKIPPED, finished_at=datetime.now(UTC)
        )
        record = replace(record, research=saltada, status=PipelineStatus.RUNNING)

        prep = self._prepare(
            execution_id,
            description,
            project_hint,
            plan_fingerprint,
            expected_status=ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
        )
        return self._resume_after_research(prep, record, requested_by, action="saltada")

    def request_more_research(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        feedback: str,
        requested_by: str,
    ) -> PipelineRun:
        """Pide más: el investigador amplía el informe y se vuelve a pausar."""
        record = self._require_awaiting_research(execution_id)
        assert record.research is not None
        if len(record.research.rounds) >= self._max_research_rounds:
            raise ConflictError(
                RESEARCH_ROUNDS_EXHAUSTED_MESSAGE.format(n=self._max_research_rounds)
            )
        anterior = record.research.current_round
        previous_report = (
            research_safety.render_report(anterior.report) if anterior is not None else None
        )

        prep = self._prepare(
            execution_id,
            description,
            project_hint,
            plan_fingerprint,
            expected_status=ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
        )
        record = replace(record, status=PipelineStatus.RUNNING)

        exec_lock, global_lock, corriendo = self._take_locks_and_run(prep, record)

        def job() -> None:
            import asyncio

            try:
                asyncio.run(
                    self._run_research(
                        prep,
                        corriendo,
                        record,
                        requested_by,
                        feedback=feedback,
                        previous_report=previous_report,
                        initial=False,
                    )
                )
            finally:
                global_lock.__exit__(None, None, None)
                exec_lock.__exit__(None, None, None)

        logger.info(
            "pipeline_investigacion_ampliacion",
            execution_id=record.execution_id,
            requested_by=requested_by,
        )
        self._background.submit(job)
        return record

    def _resume_after_research(
        self, prep: _Prepared, record: PipelineRun, requested_by: str, *, action: str
    ) -> PipelineRun:
        """Reanuda tras la decisión sobre la investigación: diseño o developer.

        En una tarea visual, la fase de diseño va DESPUÉS de la investigación
        (ADR 0020): el informe aprobado alimenta al Diseñador y el pipeline
        volverá a pausarse en `awaiting_design_approval`. En una no visual, se
        continúa directo con el developer.
        """
        exec_lock, global_lock, corriendo = self._take_locks_and_run(prep, record)
        visual = prep.execution.visual

        def job() -> None:
            import asyncio

            try:
                if visual:
                    # Preparar y preflight ya corrieron en la ronda inicial.
                    asyncio.run(
                        self._run_design(prep, corriendo, record, requested_by, initial=False)
                    )
                else:
                    asyncio.run(self._run_continuation(prep, corriendo, record, requested_by))
            finally:
                global_lock.__exit__(None, None, None)
                exec_lock.__exit__(None, None, None)

        logger.info(
            "pipeline_investigacion_reanudada",
            execution_id=record.execution_id,
            action=action,
            requested_by=requested_by,
            visual=visual,
        )
        self._background.submit(job)
        return record

    def _require_awaiting_research(self, execution_id: str) -> PipelineRun:
        """El registro del pipeline, si espera la aprobación de una investigación."""
        record = self._pipelines.get(execution_id)
        if record is None or record.status is not PipelineStatus.AWAITING_RESEARCH_APPROVAL:
            raise ConflictError(NOT_AWAITING_RESEARCH_MESSAGE)
        return record

    # --- Reanudación de la fase de diseño (ADR 0019) ------------------------

    def approve_design(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        requested_by: str,
    ) -> PipelineRun:
        """Aprueba el mockup actual y reanuda el pipeline desde el developer.

        El mockup aprobado viaja al developer como parte de su prompt. Como
        `start`, valida y toma los dos bloqueos de forma síncrona antes de arrancar
        el trabajo en segundo plano.
        """
        record = self._require_awaiting_design(execution_id)
        assert record.design is not None
        aprobada = record.design.current_round
        if aprobada is None:
            raise ConflictError(NO_DESIGN_MESSAGE)

        prep = self._prepare(
            execution_id,
            description,
            project_hint,
            plan_fingerprint,
            approved_design=aprobada.mockup_html,
            research_report=_approved_research_text(record),
            expected_status=ExecutionStatus.AWAITING_DESIGN_APPROVAL,
        )

        aprobado = replace(
            record.design,
            status=DesignStatus.APPROVED,
            approved_round=aprobada.round,
            finished_at=datetime.now(UTC),
        )
        record = replace(record, design=aprobado, status=PipelineStatus.RUNNING)
        return self._resume_from_developer(prep, record, requested_by, action="aprobado")

    def skip_design(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        requested_by: str,
    ) -> PipelineRun:
        """Salta el diseño y reanuda el pipeline sin mockup (developer sin diseño)."""
        record = self._require_awaiting_design(execution_id)
        assert record.design is not None

        prep = self._prepare(
            execution_id,
            description,
            project_hint,
            plan_fingerprint,
            research_report=_approved_research_text(record),
            expected_status=ExecutionStatus.AWAITING_DESIGN_APPROVAL,
        )

        saltado = replace(record.design, status=DesignStatus.SKIPPED, finished_at=datetime.now(UTC))
        record = replace(record, design=saltado, status=PipelineStatus.RUNNING)
        return self._resume_from_developer(prep, record, requested_by, action="saltado")

    def request_design_changes(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        feedback: str,
        requested_by: str,
    ) -> PipelineRun:
        """Pide cambios: el diseñador itera sobre el mockup y se vuelve a pausar."""
        record = self._require_awaiting_design(execution_id)
        assert record.design is not None
        if len(record.design.rounds) >= self._max_design_rounds:
            raise ConflictError(DESIGN_ROUNDS_EXHAUSTED_MESSAGE.format(n=self._max_design_rounds))
        anterior = record.design.current_round
        previous_html = anterior.mockup_html if anterior is not None else None

        prep = self._prepare(
            execution_id,
            description,
            project_hint,
            plan_fingerprint,
            expected_status=ExecutionStatus.AWAITING_DESIGN_APPROVAL,
        )
        record = replace(record, status=PipelineStatus.RUNNING)

        exec_lock, global_lock, corriendo = self._take_locks_and_run(prep, record)

        def job() -> None:
            import asyncio

            try:
                asyncio.run(
                    self._run_design(
                        prep,
                        corriendo,
                        record,
                        requested_by,
                        feedback=feedback,
                        previous_html=previous_html,
                        initial=False,
                    )
                )
            finally:
                global_lock.__exit__(None, None, None)
                exec_lock.__exit__(None, None, None)

        logger.info(
            "pipeline_diseno_cambios", execution_id=record.execution_id, requested_by=requested_by
        )
        self._background.submit(job)
        return record

    def _resume_from_developer(
        self, prep: _Prepared, record: PipelineRun, requested_by: str, *, action: str
    ) -> PipelineRun:
        """Toma los bloqueos, persiste el estado del diseño y arranca el developer."""
        exec_lock, global_lock, corriendo = self._take_locks_and_run(prep, record)

        def job() -> None:
            import asyncio

            try:
                asyncio.run(self._run_continuation(prep, corriendo, record, requested_by))
            finally:
                global_lock.__exit__(None, None, None)
                exec_lock.__exit__(None, None, None)

        logger.info(
            "pipeline_diseno_reanudado",
            execution_id=record.execution_id,
            action=action,
            requested_by=requested_by,
        )
        self._background.submit(job)
        return record

    def _take_locks_and_run(
        self, prep: _Prepared, record: PipelineRun
    ) -> tuple[AbstractContextManager[None], AbstractContextManager[None], ExecutionRecord]:
        """Toma los dos bloqueos, persiste el registro y pasa la ejecución a running.

        Reanudar es, como arrancar, síncrono: dos reanudaciones simultáneas dan 409
        sin tocar nada. Devuelve los bloqueos (para que el trabajo los suelte al
        acabar) y la ejecución ya en `running_pipeline`.
        """
        exec_lock = self._acquire(prep.execution.execution_id.value, LOCKED_MESSAGE)
        try:
            global_lock = self._acquire(GLOBAL_LOCK_KEY, GLOBAL_LOCKED_MESSAGE)
        except ConflictError:
            exec_lock.__exit__(None, None, None)
            raise

        try:
            self._pipelines.update(record)
            corriendo = self._transition(
                prep.execution, ExecutionStatus.RUNNING_PIPELINE, reason=None
            )
        except BaseException:
            global_lock.__exit__(None, None, None)
            exec_lock.__exit__(None, None, None)
            raise
        return exec_lock, global_lock, corriendo

    def _require_awaiting_design(self, execution_id: str) -> PipelineRun:
        """El registro del pipeline, si está esperando la aprobación de un diseño."""
        record = self._pipelines.get(execution_id)
        if record is None or record.status is not PipelineStatus.AWAITING_DESIGN_APPROVAL:
            raise ConflictError(NOT_AWAITING_DESIGN_MESSAGE)
        return record

    def _acquire(self, key: str, message: str) -> AbstractContextManager[None]:
        gestor = self._lock.hold(key)
        try:
            gestor.__enter__()
        except LockNotAvailableError as exc:
            raise ConflictError(message) from exc
        return gestor

    # --- Preparación (sin efectos duraderos) --------------------------------

    def _prepare(
        self,
        execution_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        *,
        approved_design: str | None = None,
        research_report: str | None = None,
        expected_status: ExecutionStatus = ExecutionStatus.PREPARED,
    ) -> _Prepared:
        ejecucion = self._load_execution(execution_id)
        if ejecucion.status is not expected_status or ejecucion.workspace_id is None:
            mensajes_por_estado = {
                ExecutionStatus.PREPARED: NOT_PREPARED_MESSAGE,
                ExecutionStatus.AWAITING_DESIGN_APPROVAL: NOT_AWAITING_DESIGN_MESSAGE,
                ExecutionStatus.AWAITING_RESEARCH_APPROVAL: NOT_AWAITING_RESEARCH_MESSAGE,
            }
            raise ConflictError(mensajes_por_estado[expected_status])

        workspace = self._workspaces.get(ejecucion.workspace_id)
        if workspace is None:
            raise ConflictError(UNMANAGED_WORKSPACE_MESSAGE)

        proyecto = self._catalog.get(ejecucion.project_key)
        if proyecto is None:
            raise ConflictError("El proyecto de la ejecución ya no está en el catálogo.")

        if not proyecto.capabilities.has(agent_run_rules.REQUIRED_CAPABILITY):
            raise DomainValidationError(
                f"El proyecto '{proyecto.key.value}' no declara la capacidad "
                f"'{agent_run_rules.REQUIRED_CAPABILITY.value}', necesaria para el pipeline."
            )

        descripcion = agent_prompt.normalize_description(description)
        self._verify_task(ejecucion, descripcion, project_hint, plan_fingerprint)

        modelo = self._resolve_developer_model(proyecto)
        prompt = agent_prompt.build_prompt(
            project_key=proyecto.key,
            branch=ejecucion.branch.value,
            steps=ejecucion.steps,
            description=descripcion,
            approved_design=approved_design,
            research_report=research_report,
        )

        entrada = command_target.find_worktree(
            self._git.list_worktrees(proyecto.local_path), workspace.path
        )
        if entrada is None:
            raise ConflictError(NOT_A_WORKTREE_MESSAGE)

        try:
            invocacion = agent_target.build_agent_invocation(
                binary_path=self._binary_path,
                model=modelo,
                prompt=prompt,
                timeout_seconds=self._agent_timeout_seconds,
                max_budget_usd=self._agent_max_budget_usd,
                workspace_path=workspace.path,
                project_local_path=proyecto.local_path,
                project_workspace_path=proyecto.workspace_path,
                worktree=entrada,
                execution_branch=ejecucion.branch.value,
                default_branch=proyecto.default_branch,
            )
        except command_target.CommandTargetError as exc:
            raise ConflictError(str(exc)) from exc

        return _Prepared(
            ejecucion,
            workspace,
            proyecto,
            entrada,
            modelo,
            prompt,
            invocacion,
            descripcion,
            project_hint,
        )

    def _load_execution(self, execution_id: str) -> ExecutionRecord:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            raise NotFoundError(EXECUTION_NOT_FOUND) from exc
        record = self._executions.get(identificador)
        if record is None:
            raise NotFoundError(EXECUTION_NOT_FOUND)
        return record

    def _verify_task(
        self,
        ejecucion: ExecutionRecord,
        descripcion: str,
        project_hint: ProjectKey | None,
        recibida: str,
    ) -> None:
        """Ata la descripción recibida a la ejecución que la aprobó (ADR 0010).

        Las tres comprobaciones en tiempo constante del Claude Code Adapter,
        reutilizadas: sin ellas, el prompt del developer podría construirse a
        partir de una tarea distinta de la que originó la ejecución.
        """
        digest = execution_rules.description_digest(descripcion)
        # Si la ejecución nació de un desbloqueo por administrador (ADR 0016), el
        # plan se recalcula con esa marca: si no, el clasificador volvería a
        # bloquearlo y la huella no coincidiría. La marca vive en la ejecución, no
        # llega del cliente.
        plan = self._planner.execute(
            WorkRequest(
                id=ejecucion.work_request_id, description=descripcion, project_hint=project_hint
            ),
            unblocked=ejecucion.unblocked,
        )
        calculada = execution_rules.plan_fingerprint(plan)
        coincide = (
            hmac.compare_digest(digest, ejecucion.description_digest)
            and hmac.compare_digest(calculada, ejecucion.plan_fingerprint)
            and hmac.compare_digest(calculada, recibida.strip().lower())
        )
        if not coincide:
            logger.info("pipeline_tarea_no_coincide", execution_id=ejecucion.execution_id.value)
            raise ConflictError(MISMATCH_MESSAGE)

    def _resolve_developer_model(self, proyecto: ProjectMetadata) -> str:
        """Modelo de Anthropic para el rol 'developer'. Nunca del cliente.

        El developer es siempre quien implementa el cambio; su ejecución real es
        el Claude Code Adapter, que solo sabe lanzar Anthropic (ADR 0010). Manda
        la **plantilla de equipo** (el panel, ADR 0018/0021) — es lo que el
        administrador ve y edita —, con `preferred_agents` del proyecto como
        respaldo. Sin modelo de Anthropic en ninguna de las dos, no hay pipeline.
        """
        if self._team_roster is not None:
            miembro = self._team_roster.member(AgentRole.DEVELOPER)
            if miembro is not None and miembro.provider == agent_run_rules.REQUIRED_PROVIDER:
                return miembro.model
        for preferido in proyecto.preferred_agents:
            if preferido.role is AgentRole.DEVELOPER and (
                preferido.provider == agent_run_rules.REQUIRED_PROVIDER
            ):
                return preferido.model
        raise ConflictError(NO_MODEL_MESSAGE)

    # --- Orquestación (en segundo plano) ------------------------------------

    async def _run(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        requested_by: str,
    ) -> None:
        """Tarea no visual: recorre el pipeline entero (ADR 0014/0015).

        Persiste cada fase; cualquier parada deja el registro y la ejecución en un
        estado terminal consultable.
        """

        async def body() -> None:
            actual = self._phase_prepare_workspace(record)
            actual = self._phase_preflight(prep, actual)
            await self._develop_and_deliver(prep, execution, actual, requested_by)

        await self._guarded(execution, record.execution_id, body)

    async def _run_design(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        requested_by: str,
        *,
        feedback: str | None = None,
        previous_html: str | None = None,
        initial: bool = True,
    ) -> None:
        """Fase de diseño (ADR 0019): genera el mockup y se pausa esperando a humano.

        En la ronda inicial recorre preparar → preflight → diseño. Al iterar (pedir
        cambios) solo repite la fase de diseño: preparar y preflight ya corrieron.
        Al terminar con éxito, el pipeline queda en `awaiting_design_approval` sin
        estado terminal: el trabajo acaba y suelta el bloqueo, a la espera humana.
        """

        async def body() -> None:
            actual = record
            if initial:
                actual = self._phase_prepare_workspace(actual)
                actual = self._phase_preflight(prep, actual)
            await self._phase_design(
                prep, execution, actual, feedback=feedback, previous_html=previous_html
            )

        await self._guarded(execution, record.execution_id, body)

    async def _run_research(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        requested_by: str,
        *,
        feedback: str | None = None,
        previous_report: str | None = None,
        initial: bool = True,
    ) -> None:
        """Fase de investigación (ADR 0020): genera el informe y pausa el pipeline.

        En la ronda inicial recorre preparar → preflight → investigación. Al
        ampliar ("pedir más") solo repite la investigación. Al terminar con
        éxito, queda en `awaiting_research_approval` sin estado terminal: el
        trabajo acaba y suelta el bloqueo, a la espera humana.
        """

        async def body() -> None:
            actual = record
            if initial:
                actual = self._phase_prepare_workspace(actual)
                actual = self._phase_preflight(prep, actual)
            await self._phase_research(
                prep, execution, actual, feedback=feedback, previous_report=previous_report
            )

        await self._guarded(execution, record.execution_id, body)

    async def _phase_research(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        *,
        feedback: str | None,
        previous_report: str | None,
    ) -> PipelineRun:
        """Genera (o amplía) el informe, lo audita Seguridad, y pausa el pipeline.

        El investigador es un agente de rol de solo lectura cuya única ventana
        extra es el puerto de búsqueda web (ADR 0020). Su informe pasa SIEMPRE
        por la auditoría del agente de Seguridad antes de esperar aprobación: un
        veto (inyección de instrucciones, fuentes inapropiadas) detiene el
        pipeline como cualquier otro, y una auditoría ilegible falla cerrado.
        """
        assert self._researcher is not None and self._research_auditor is not None

        existentes = record.research.rounds if record.research is not None else ()
        inicio = (
            record.research.started_at
            if record.research is not None and record.research.started_at is not None
            else datetime.now(UTC)
        )
        en_curso = ResearchPhase(
            status=ResearchStatus.RUNNING, rounds=existentes, started_at=inicio
        )
        record = replace(record, research=en_curso, updated_at=datetime.now(UTC))
        self._pipelines.update(record)

        contexto = RoleAgentContext(
            request=WorkRequest(
                id=execution.work_request_id,
                description=prep.description,
                project_hint=prep.project_hint,
            ),
            project=prep.project.key,
        )
        try:
            informe = await self._researcher.investigate(
                contexto,
                feedback=feedback,
                previous_report=previous_report,
                project_briefing=project_briefing.build_project_briefing(prep.project),
                internal_docs=self._internal_docs(prep),
            )
        except RoleAgentError as exc:
            record = self._fail_research(record, en_curso, str(exc) or RESEARCH_FAILED)
            raise _Halt(record, ExecutionStatus.FAILED) from exc

        # Auditoría de seguridad sobre el informe renderizado (fail-closed).
        texto = research_safety.render_report(informe)
        try:
            verdict = await self._research_auditor.audit_research(
                replace(contexto, research_report=texto)
            )
        except RoleAgentError as exc:
            detalle = f"{RESEARCH_AUDIT_FAILED} ({exc})"
            record = self._fail_research(record, en_curso, detalle)
            raise _Halt(record, ExecutionStatus.FAILED) from exc

        if verdict.blocks_delivery:
            vetada = replace(en_curso, status=ResearchStatus.VETOED, finished_at=datetime.now(UTC))
            record = replace(
                record,
                research=vetada,
                security=_to_security_outcome(verdict),
                phases=pipeline_rules.skip_remaining(
                    record.phases, after=PipelinePhaseName.PREFLIGHT
                ),
            )
            record = self._finalize(record, PipelineStatus.SECURITY_VETOED, reason=RESEARCH_VETO)
            raise _Halt(record, ExecutionStatus.SECURITY_VETOED)

        ronda = ResearchRound(
            round=len(existentes) + 1,
            report=informe,
            feedback=feedback,
            created_at=datetime.now(UTC),
        )
        ahora = datetime.now(UTC)
        record = replace(
            record,
            research=ResearchPhase(
                status=ResearchStatus.AWAITING_APPROVAL,
                rounds=existentes + (ronda,),
                started_at=inicio,
            ),
            status=PipelineStatus.AWAITING_RESEARCH_APPROVAL,
            updated_at=ahora,
        )
        self._pipelines.update(record)
        self._transition(execution, ExecutionStatus.AWAITING_RESEARCH_APPROVAL, reason=None)
        logger.info(
            "pipeline_investigacion_espera", execution_id=record.execution_id, round=ronda.round
        )
        return record

    def _fail_research(
        self, record: PipelineRun, en_curso: ResearchPhase, reason: str
    ) -> PipelineRun:
        """Cierra la fase de investigación en fallo y el pipeline en `failed`."""
        fallida = replace(en_curso, status=ResearchStatus.FAILED, finished_at=datetime.now(UTC))
        record = replace(
            record,
            research=fallida,
            phases=pipeline_rules.skip_remaining(record.phases, after=PipelinePhaseName.PREFLIGHT),
        )
        return self._finalize(record, PipelineStatus.FAILED, reason=reason)

    def _internal_docs(self, prep: _Prepared) -> str | None:
        """Documentación interna del proyecto, si hay lector cableado.

        Solo lectura y acotada por el adaptador. Un fallo al leer no tumba la
        investigación: se sigue sin documentación interna.
        """
        if self._docs_reader is None:
            return None
        try:
            return self._docs_reader.read(prep.project.local_path)
        except OSError:
            logger.warning(
                "investigacion_docs_ilegibles", execution_id=prep.execution.execution_id.value
            )
            return None

    async def _run_continuation(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        requested_by: str,
    ) -> None:
        """Reanuda un pipeline visual desde el developer (ADR 0019).

        Preparar, preflight y diseño ya quedaron registrados; esta continuación
        recorre developer → seguridad → verificaciones → qa → [corrección] →
        revisor → entrega, exactamente como una tarea no visual a partir del
        developer.
        """

        async def body() -> None:
            await self._develop_and_deliver(prep, execution, record, requested_by)

        await self._guarded(execution, record.execution_id, body)

    async def _develop_and_deliver(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        requested_by: str,
    ) -> None:
        """El tramo developer → entrega, común a las tareas visuales y no visuales."""
        record, developer_run = self._phase_developer(prep, record, requested_by)
        record = self._charge_budget(record)
        record = await self._phase_security(prep, record, execution)
        record, fallos = self._phase_verifications(prep, record)
        record, qa_ok = self._phase_qa(record)

        final_developer_run = developer_run
        final_verifications = record.verifications
        if qa_ok:
            record = self._resolve_at(record, 0)
        else:
            # qa rechaza: no se muere: entra el bucle de corrección (ADR 0015).
            # Un veto, un timeout o un fallo del developer NUNCA llegan aquí —
            # son paradas duras que ya lanzaron `_Halt` antes—.
            record, final_developer_run, final_verifications = await self._repair_loop(
                prep, record, execution, requested_by, fallos
            )
        record = await self._phase_reviewer(prep, record, final_verifications)
        record = await self._phase_delivery(prep, record, execution, final_developer_run)
        self._succeed(record, execution)

    async def _guarded(self, execution: ExecutionRecord, execution_id: str, body: _Body) -> None:
        """Corre `body`; una parada (`_Halt`) o un fallo dejan un rastro consultable.

        Nadie escucha estas llamadas: el rastro es el registro persistido, no una
        respuesta HTTP. Un `_Halt` ya trae su registro terminal; un fallo
        inesperado recarga el último registro persistido, cierra en `failed` la
        fase que estaba corriendo y usa esa fase como motivo del desenlace — no
        una constante genérica de entrega: etiquetar como "la entrega falló" un
        fallo de la fase de seguridad costó dos días de diagnóstico.
        """
        try:
            await body()
        except _Halt as halt:
            self._pipelines.update(halt.record)
            self._transition(execution, halt.execution_status, reason=halt.record.failure_reason)
            logger.info(
                "pipeline_detenido", execution_id=execution_id, status=halt.record.status.value
            )
        except Exception:
            logger.exception("pipeline_fallo_inesperado", execution_id=execution_id)
            ultimo = self._pipelines.get(execution_id)
            motivo = UNEXPECTED_FAILURE
            if ultimo is not None and ultimo.status not in TERMINAL_PIPELINE_STATUSES:
                en_curso = next(
                    (
                        fase.name
                        for fase in ultimo.phases
                        if fase.status is PipelinePhaseStatus.RUNNING
                    ),
                    None,
                )
                if en_curso is not None:
                    motivo = UNEXPECTED_PHASE_FAILURE.format(phase=en_curso.value)
                    ahora = datetime.now(UTC)
                    ultimo = replace(
                        ultimo,
                        phases=pipeline_rules.with_phase(
                            ultimo.phases,
                            en_curso,
                            PipelinePhaseStatus.FAILED,
                            detail=motivo,
                            finished_at=ahora,
                        ),
                    )
                    ultimo = replace(
                        ultimo,
                        phases=pipeline_rules.skip_remaining(ultimo.phases, after=en_curso),
                    )
                fallado = self._finalize(ultimo, PipelineStatus.FAILED, reason=motivo)
                self._pipelines.update(fallado)
            self._transition(execution, ExecutionStatus.FAILED, reason=motivo)

    async def _phase_design(
        self,
        prep: _Prepared,
        execution: ExecutionRecord,
        record: PipelineRun,
        *,
        feedback: str | None,
        previous_html: str | None,
    ) -> PipelineRun:
        """Genera (o itera) el mockup y pausa el pipeline esperando a una persona.

        El diseñador es un agente de rol de solo lectura (ADR 0013): se le pasa la
        descripción de la tarea, un resumen del proyecto y —al iterar— el mockup
        anterior y el feedback. Un mockup ilegible o inseguro es un `RoleAgentError`
        que detiene el pipeline en `failed`, nunca un diseño por defecto.
        """
        existentes = record.design.rounds if record.design is not None else ()
        inicio = (
            record.design.started_at
            if record.design is not None and record.design.started_at is not None
            else datetime.now(UTC)
        )
        en_curso = DesignPhase(status=DesignStatus.RUNNING, rounds=existentes, started_at=inicio)
        record = replace(record, design=en_curso, updated_at=datetime.now(UTC))
        self._pipelines.update(record)

        contexto = RoleAgentContext(
            request=WorkRequest(
                id=execution.work_request_id,
                description=prep.description,
                project_hint=prep.project_hint,
            ),
            project=prep.project.key,
            # El informe de investigación aprobado (ADR 0020), si lo hay: el
            # constructor del prompt lo delimita como material externo no confiable.
            research_report=_approved_research_text(record),
        )
        try:
            mockup = await self._designer.design(
                contexto,
                feedback=feedback,
                previous_html=previous_html,
                project_briefing=project_briefing.build_project_briefing(prep.project),
            )
        except RoleAgentError as exc:
            fallida = replace(en_curso, status=DesignStatus.FAILED, finished_at=datetime.now(UTC))
            record = replace(record, design=fallida)
            record = replace(
                record,
                phases=pipeline_rules.skip_remaining(
                    record.phases, after=PipelinePhaseName.PREFLIGHT
                ),
            )
            # El motivo fino (qué rechazó el mockup) viaja en el error del agente:
            # se persiste como razón, como hace la fase de seguridad, para que la
            # fase de diseño fallida sea diagnosticable sin volver a reproducirla.
            record = self._finalize(record, PipelineStatus.FAILED, reason=str(exc) or DESIGN_FAILED)
            raise _Halt(record, ExecutionStatus.FAILED) from exc

        ronda = DesignRound(
            round=len(existentes) + 1,
            mockup_html=mockup.html,
            notes=mockup.notes,
            feedback=feedback,
            created_at=datetime.now(UTC),
        )
        ahora = datetime.now(UTC)
        record = replace(
            record,
            design=DesignPhase(
                status=DesignStatus.AWAITING_APPROVAL,
                rounds=existentes + (ronda,),
                started_at=inicio,
            ),
            status=PipelineStatus.AWAITING_DESIGN_APPROVAL,
            updated_at=ahora,
        )
        self._pipelines.update(record)
        self._transition(execution, ExecutionStatus.AWAITING_DESIGN_APPROVAL, reason=None)
        logger.info("pipeline_diseno_espera", execution_id=record.execution_id, round=ronda.round)
        return record

    # --- Fases --------------------------------------------------------------

    def _phase_prepare_workspace(self, record: PipelineRun) -> PipelineRun:
        """Confirma el workspace preparado. La contención ya se validó en `_prepare`."""
        record = self._start_phase(record, PipelinePhaseName.PREPARE_WORKSPACE)
        return self._end_phase(
            record, PipelinePhaseName.PREPARE_WORKSPACE, PipelinePhaseStatus.SUCCEEDED
        )

    def _phase_preflight(self, prep: _Prepared, record: PipelineRun) -> PipelineRun:
        record = self._start_phase(record, PipelinePhaseName.PREFLIGHT)
        nombre = pipeline_rules.preflight_command(prep.project.commands, prep.project.capabilities)
        if nombre is None:
            return self._end_phase(
                record,
                PipelinePhaseName.PREFLIGHT,
                PipelinePhaseStatus.SUCCEEDED,
                detail="El proyecto no declara un comando de preflight.",
            )

        estado, _ = self._run_command(prep, nombre)
        if estado is not CommandRunStatus.SUCCEEDED:
            record = self._end_phase(
                record,
                PipelinePhaseName.PREFLIGHT,
                PipelinePhaseStatus.FAILED,
                detail=PREFLIGHT_FAILED,
            )
            raise self._halt(record, PipelinePhaseName.PREFLIGHT, PREFLIGHT_FAILED)
        return self._end_phase(record, PipelinePhaseName.PREFLIGHT, PipelinePhaseStatus.SUCCEEDED)

    def _phase_developer(
        self, prep: _Prepared, record: PipelineRun, requested_by: str
    ) -> tuple[PipelineRun, AgentRunRecord]:
        record = self._start_phase(record, PipelinePhaseName.DEVELOPER)
        run = self._run_developer(
            prep,
            requested_by,
            invocation=prep.invocation,
            run_request_id=f"pipeline--{prep.execution.execution_id.value}",
        )
        record = replace(record, developer_agent_run_id=run.agent_run_id.value, changes=run.changes)

        if run.status is AgentRunStatus.TIMED_OUT:
            record = self._end_phase(
                record,
                PipelinePhaseName.DEVELOPER,
                PipelinePhaseStatus.FAILED,
                detail=DEVELOPER_TIMED_OUT,
            )
            raise self._halt(record, PipelinePhaseName.DEVELOPER, DEVELOPER_TIMED_OUT)
        if run.status is AgentRunStatus.FAILED:
            # Un 429 por límite de uso de Claude Code no es un fallo del cambio:
            # se distingue con un desenlace honesto para no mandar a depurar algo
            # que solo hay que reintentar cuando la sesión se restablezca.
            detalle = (
                DEVELOPER_USAGE_LIMIT
                if agent_run_rules.indicates_usage_limit(run.output.stdout)
                else DEVELOPER_FAILED
            )
            record = self._end_phase(
                record,
                PipelinePhaseName.DEVELOPER,
                PipelinePhaseStatus.FAILED,
                detail=detalle,
            )
            raise self._halt(record, PipelinePhaseName.DEVELOPER, detalle)

        return (
            self._end_phase(record, PipelinePhaseName.DEVELOPER, PipelinePhaseStatus.SUCCEEDED),
            run,
        )

    async def _phase_security(
        self, prep: _Prepared, record: PipelineRun, execution: ExecutionRecord
    ) -> PipelineRun:
        record = self._start_phase(record, PipelinePhaseName.SECURITY)

        diff = self._diff_reader.diff(prep.workspace.path)
        if diff is None:
            # Fallo cerrado: sin diff, seguridad no puede revisar, y no se degrada
            # a un visto bueno por defecto (ADR 0013).
            record = self._end_phase(
                record,
                PipelinePhaseName.SECURITY,
                PipelinePhaseStatus.FAILED,
                detail=DIFF_UNAVAILABLE,
            )
            raise self._halt(record, PipelinePhaseName.SECURITY, DIFF_UNAVAILABLE)

        contexto = RoleAgentContext(
            request=WorkRequest(
                id=execution.work_request_id,
                description=prep.description,
                project_hint=prep.project_hint,
            ),
            project=prep.project.key,
            diff=diff.diff,
        )
        try:
            verdict = await self._security.run(contexto)
        except RoleAgentError as exc:
            # El motivo fino (JSON inválido, schema incorrecto...) viaja en el
            # propio mensaje de `exc` — se persiste tal cual para que la fase
            # sea diagnosticable desde la BD, en vez de una constante genérica.
            detalle = str(exc)
            record = self._end_phase(
                record,
                PipelinePhaseName.SECURITY,
                PipelinePhaseStatus.FAILED,
                detail=detalle,
            )
            raise self._halt(record, PipelinePhaseName.SECURITY, detalle) from exc

        outcome = _to_security_outcome(verdict)
        record = replace(record, security=outcome)

        if verdict.blocks_delivery:
            record = self._end_phase(
                record, PipelinePhaseName.SECURITY, PipelinePhaseStatus.VETOED, detail=SECURITY_VETO
            )
            record = replace(
                record,
                phases=pipeline_rules.skip_remaining(
                    record.phases, after=PipelinePhaseName.SECURITY
                ),
            )
            record = self._finalize(record, PipelineStatus.SECURITY_VETOED, reason=SECURITY_VETO)
            raise _Halt(record, ExecutionStatus.SECURITY_VETOED)

        return self._end_phase(record, PipelinePhaseName.SECURITY, PipelinePhaseStatus.SUCCEEDED)

    def _phase_verifications(
        self, prep: _Prepared, record: PipelineRun
    ) -> tuple[PipelineRun, tuple[tuple[str, CommandOutput], ...]]:
        """Corre las verificaciones de la ronda inicial. Devuelve los fallos crudos.

        Una **preparación de dependencias** que falla es una parada dura, no un
        test rojo: la cadena de herramientas no responde, igual que el preflight
        (ADR 0015). Los fallos de las verificaciones (con su salida ya redactada)
        se devuelven para alimentar, si hace falta, el prompt de la primera ronda
        de corrección; nunca se persisten.
        """
        record = self._start_phase(record, PipelinePhaseName.VERIFICATIONS)

        fallo_prep, resultados, fallos = self._run_verifications(prep)
        if fallo_prep is not None:
            record = self._end_phase(
                record,
                PipelinePhaseName.VERIFICATIONS,
                PipelinePhaseStatus.FAILED,
                detail=PREPARATION_FAILED + " (" + fallo_prep.value + ")",
            )
            raise self._halt(record, PipelinePhaseName.VERIFICATIONS, PREPARATION_FAILED)

        record = replace(record, verifications=resultados)
        record = self._end_phase(
            record, PipelinePhaseName.VERIFICATIONS, PipelinePhaseStatus.SUCCEEDED
        )
        return record, fallos

    def _phase_qa(self, record: PipelineRun) -> tuple[PipelineRun, bool]:
        """Evalúa qa de la ronda inicial. NO se muere si rechaza: devuelve `ok`.

        A diferencia del ADR 0014, un qa en rojo ya no lanza `_Halt`: quien llama
        decide si entra al bucle de corrección o, con el bucle agotado/desactivado,
        cierra el pipeline en `failed`. El resultado de esta ronda (rojo) queda
        persistido tal cual: el nivel superior refleja la ronda inicial (ADR 0015).
        """
        record = self._start_phase(record, PipelinePhaseName.QA)
        if pipeline_rules.qa_passed(record.verifications):
            record = self._end_phase(record, PipelinePhaseName.QA, PipelinePhaseStatus.SUCCEEDED)
            return record, True

        fallidas = ", ".join(pipeline_rules.failed_verifications(record.verifications))
        detalle = f"{QA_FAILED} ({fallidas})" if fallidas else QA_FAILED
        record = self._end_phase(
            record, PipelinePhaseName.QA, PipelinePhaseStatus.FAILED, detail=detalle
        )
        return record, False

    async def _phase_reviewer(
        self,
        prep: _Prepared,
        record: PipelineRun,
        final_verifications: tuple[VerificationRecord, ...],
    ) -> PipelineRun:
        record = self._start_phase(record, PipelinePhaseName.REVIEWER)

        diff = self._diff_reader.diff(prep.workspace.path)
        contexto = RoleAgentContext(
            request=WorkRequest(
                id=record.execution_id,
                description=prep.description,
                project_hint=prep.project_hint,
            ),
            project=prep.project.key,
            diff=None if diff is None else diff.diff,
            verifications=tuple(
                VerificationOutcome(name=v.name, passed=v.passed) for v in final_verifications
            ),
            design_summary=_design_summary(record),
            research_summary=_research_summary(record),
        )
        try:
            report = await self._reviewer.run(contexto)
        except RoleAgentError:
            record = self._end_phase(
                record,
                PipelinePhaseName.REVIEWER,
                PipelinePhaseStatus.FAILED,
                detail=REVIEWER_ERROR,
            )
            raise self._halt(record, PipelinePhaseName.REVIEWER, REVIEWER_ERROR) from None

        ruta = self._report_store.save_report(
            execution_id=record.execution_id, markdown=report.markdown
        )
        record = replace(record, report=ReportArtifact(path=ruta, markdown=report.markdown))
        return self._end_phase(record, PipelinePhaseName.REVIEWER, PipelinePhaseStatus.SUCCEEDED)

    async def _phase_delivery(
        self,
        prep: _Prepared,
        record: PipelineRun,
        execution: ExecutionRecord,
        developer_run: AgentRunRecord,
    ) -> PipelineRun:
        record = self._start_phase(record, PipelinePhaseName.DELIVERY)

        if not self._delivery_enabled:
            # Sin entrega activada, el pipeline termina en `awaiting_approval` sin
            # ningún efecto externo (ni commit, ni push, ni Pull Request).
            return self._end_phase(
                record,
                PipelinePhaseName.DELIVERY,
                PipelinePhaseStatus.SKIPPED,
                detail="La entrega no está activada en esta instancia.",
            )

        if not delivery_rules.approval_satisfied(execution):
            record = self._end_phase(
                record,
                PipelinePhaseName.DELIVERY,
                PipelinePhaseStatus.FAILED,
                detail=DELIVERY_APPROVAL_MISSING,
            )
            raise self._halt(record, PipelinePhaseName.DELIVERY, DELIVERY_APPROVAL_MISSING)

        rama = execution.branch.value
        base = prep.project.default_branch
        if not is_publishable_branch(rama) or rama == base:
            record = self._end_phase(
                record,
                PipelinePhaseName.DELIVERY,
                PipelinePhaseStatus.FAILED,
                detail=DELIVERY_FAILED,
            )
            raise self._halt(record, PipelinePhaseName.DELIVERY, DELIVERY_FAILED)

        try:
            self._publisher.commit_all(
                workspace_path=prep.workspace.path,
                branch=rama,
                message=delivery_rules.build_commit_message(execution),
            )
            self._publisher.push_branch(repository=prep.project.local_path, branch=rama)
            pull_request = await self._provider.open_pull_request(
                prep.project.repository,
                branch=rama,
                base=base,
                title=delivery_rules.build_pull_request_title(execution),
                body=delivery_rules.build_pull_request_body(execution, developer_run),
            )
        except GitPublishError as exc:
            record = self._end_phase(
                record, PipelinePhaseName.DELIVERY, PipelinePhaseStatus.FAILED, detail=str(exc)
            )
            raise self._halt(record, PipelinePhaseName.DELIVERY, DELIVERY_FAILED) from exc

        record = replace(record, pull_request=pull_request)
        return self._end_phase(record, PipelinePhaseName.DELIVERY, PipelinePhaseStatus.SUCCEEDED)

    # --- Ejecutores de bajo nivel -------------------------------------------

    def _run_command(
        self, prep: _Prepared, nombre: CommandName
    ) -> tuple[CommandRunStatus, CommandOutput]:
        """Corre un comando del catálogo por el mismo camino que el Command Runner.

        Reutiliza `command_policy` (implícito en el catálogo ya validado),
        `command_target.build_invocation` y `command_run_rules`: sin shell, sin
        comando libre, con el plazo del dominio. No crea un `CommandRun` aparte:
        el resultado tipado vive en el registro del pipeline.

        Devuelve, además del estado, la **salida ya redactada** (`output_safety`):
        no se persiste, pero alimenta el prompt de corrección cuando una
        verificación falla (ADR 0015).
        """
        comando = prep.project.commands.get(nombre)
        if comando is None:  # pragma: no cover - quien llama ya comprobó que existe
            return CommandRunStatus.FAILED, CommandOutput()
        invocacion = command_target.build_invocation(
            command=comando,
            timeout_seconds=command_run_rules.timeout_for(nombre),
            workspace_path=prep.workspace.path,
            project_local_path=prep.project.local_path,
            project_workspace_path=prep.project.workspace_path,
            worktree=prep.worktree,
            execution_branch=prep.execution.branch.value,
            default_branch=prep.project.default_branch,
            network=command_run_rules.requires_network(nombre),
        )
        resultado = self._command_executor.run(invocacion)
        estado = command_run_rules.status_for(resultado.exit_code, resultado.timed_out)
        salida = output_safety.safe_output(
            resultado.stdout,
            resultado.stderr,
            known_paths=command_target.known_paths(
                workspace_path=prep.workspace.path,
                project_local_path=prep.project.local_path,
                project_workspace_path=prep.project.workspace_path,
            ),
        )
        logger.info(
            "pipeline_verificacion",
            execution_id=prep.execution.execution_id.value,
            command=nombre.value,
            status=estado.value,
        )
        return estado, salida

    def _run_verifications(
        self, prep: _Prepared
    ) -> tuple[
        CommandName | None, tuple[VerificationRecord, ...], tuple[tuple[str, CommandOutput], ...]
    ]:
        """Corre preparaciones y verificaciones del catálogo. Común a todas las rondas.

        Devuelve `(preparación_fallida, resultados, fallos)`: la preparación que
        reventó (o `None`), un `VerificationRecord` por comando, y los pares
        `(nombre, salida redactada)` de las que no pasaron. Ni la salida ni los
        fallos se persisten: solo viajan al prompt de corrección.
        """
        nombres = verification_rules.verification_commands(
            prep.project.commands, prep.project.capabilities
        )
        preparaciones = preparation_rules.preparation_commands(
            nombres, prep.project.commands, prep.project.capabilities
        )
        for preparacion in preparaciones:
            estado, _ = self._run_command(prep, preparacion)
            if estado is not CommandRunStatus.SUCCEEDED:
                return preparacion, (), ()

        resultados: list[VerificationRecord] = []
        fallos: list[tuple[str, CommandOutput]] = []
        for nombre in nombres:
            estado, salida = self._run_command(prep, nombre)
            resultados.append(
                VerificationRecord(name=nombre.value, status=estado.value, exit_code=None)
            )
            if estado is not CommandRunStatus.SUCCEEDED:
                fallos.append((nombre.value, salida))
        return None, tuple(resultados), tuple(fallos)

    def _run_developer(
        self,
        prep: _Prepared,
        requested_by: str,
        *,
        invocation: AgentInvocation,
        run_request_id: str,
    ) -> AgentRunRecord:
        """Lanza el developer (Claude Code) y persiste su `AgentRunRecord`.

        Mismo desenlace y misma redacción que `RunClaudeAgent._execute_and_record`,
        pero orquestado por el pipeline, que ya sostiene los bloqueos. La
        `invocation` y el `run_request_id` los aporta quien llama: la ronda inicial
        pasa la invocación original; cada corrección pasa una derivada con el
        prompt de corrección y un `run_request_id` propio, para que cada ronda deje
        su propio `AgentRunRecord` (ADR 0015).
        """
        run_id = agent_run_rules.build_agent_run_id(run_request_id)
        inicio = datetime.now(UTC)

        inicial = AgentRunRecord(
            agent_run_id=run_id,
            agent_run_request_id=run_request_id,
            execution_id=prep.execution.execution_id.value,
            workspace_id=prep.workspace.workspace_id,
            project_key=prep.project.key,
            model=prep.model,
            status=AgentRunStatus.RUNNING,
            timeout_seconds=invocation.timeout_seconds,
            started_at=inicio,
            requested_by=requested_by,
            prompt_digest=agent_run_rules.prompt_digest(invocation.prompt),
            plan_fingerprint=prep.execution.plan_fingerprint,
            prompt_chars=len(invocation.prompt),
        )
        try:
            self._agent_runs.save_new(inicial)
        except AgentRunAlreadyExistsError:
            # El pipeline es único por ejecución (lo garantiza save_new del
            # pipeline), así que esto no debería ocurrir; si ocurre, se reutiliza.
            self._agent_runs.update(inicial)

        resultado = self._agent_executor.run(invocation)
        cambios = self._change_inspector.changes_in(prep.workspace.path)
        estado = agent_run_rules.status_for(resultado.exit_code, resultado.timed_out)

        terminado = replace(
            inicial,
            status=estado,
            finished_at=datetime.now(UTC),
            exit_code=resultado.exit_code,
            duration_ms=resultado.duration_ms,
            output=output_safety.safe_output(
                resultado.stdout,
                resultado.stderr,
                known_paths=command_target.known_paths(
                    workspace_path=prep.workspace.path,
                    project_local_path=prep.project.local_path,
                    project_workspace_path=prep.project.workspace_path,
                ),
            ),
            changes=cambios,
            warnings=agent_run_rules.warnings_for(estado, cambios),
        )
        self._agent_runs.update(terminado)
        logger.info(
            "pipeline_developer_terminado",
            execution_id=prep.execution.execution_id.value,
            status=estado.value,
        )
        return terminado

    # --- Bucle de corrección automática (ADR 0015) --------------------------

    def _charge_budget(self, record: PipelineRun) -> PipelineRun:
        """Suma al coste acumulado el presupuesto asignado a una ronda del developer.

        No es el gasto real —el ejecutor no lo reporta (ADR 0010)—, sino el tope
        `AFA_AGENT_MAX_BUDGET_USD` que acota cada invocación. Se persiste para que
        el coste acumulado sea visible por API y en la UI (ADR 0015).
        """
        actualizado = replace(record, budget_usd=record.budget_usd + self._agent_max_budget_usd)
        self._pipelines.update(actualizado)
        return actualizado

    def _resolve_at(self, record: PipelineRun, attempt: int) -> PipelineRun:
        """Marca en qué ronda el pipeline logró el verde y lo persiste."""
        actualizado = replace(record, resolved_attempt=attempt)
        self._pipelines.update(actualizado)
        return actualizado

    async def _repair_loop(
        self,
        prep: _Prepared,
        record: PipelineRun,
        execution: ExecutionRecord,
        requested_by: str,
        fallos: tuple[tuple[str, CommandOutput], ...],
    ) -> tuple[PipelineRun, AgentRunRecord, tuple[VerificationRecord, ...]]:
        """Reintenta la corrección hasta `max_repairs` rondas (ADR 0015).

        Cada ronda reinvoca al developer sobre el MISMO workspace con la tarea
        original más los fallos concretos de la ronda anterior, y repite seguridad
        → verificaciones → qa. Un veto, un timeout o un fallo del developer, o una
        preparación rota, son paradas duras dentro de la ronda (lanzan `_Halt`).
        Si una ronda logra el verde, devuelve el developer y las verificaciones de
        esa ronda, para que revisor y entrega trabajen sobre el estado final.
        Agotadas las rondas sin verde, cierra el pipeline en `failed` con el
        historial completo.
        """
        if self._max_repairs <= 0:
            # Bucle desactivado: qa rojo = fallo inmediato, como en el ADR 0014.
            raise self._halt(
                record, PipelinePhaseName.QA, record.phase(PipelinePhaseName.QA).detail or QA_FAILED
            )

        failures_text = pipeline_rules.build_failure_digest(fallos)
        for attempt in range(1, self._max_repairs + 1):
            ronda = RepairRound(attempt=attempt, phases=pipeline_rules.initial_repair_phases())
            record = replace(record, repairs=record.repairs + (ronda,))
            self._pipelines.update(record)
            logger.info(
                "pipeline_correccion_inicio",
                execution_id=record.execution_id,
                attempt=attempt,
                max=self._max_repairs,
            )

            record, developer_run = self._repair_developer(
                prep, record, requested_by, attempt, failures_text
            )
            record = self._charge_budget(record)
            record = await self._repair_security(prep, record, execution)
            record, qa_ok, fallos = self._repair_verify_qa(prep, record)

            if qa_ok:
                record = self._resolve_at(record, attempt)
                logger.info(
                    "pipeline_correccion_exito", execution_id=record.execution_id, attempt=attempt
                )
                return record, developer_run, record.repairs[-1].verifications

            failures_text = pipeline_rules.build_failure_digest(fallos)

        # Agotadas: se cierra en failed con el historial completo persistido.
        detalle = REPAIRS_EXHAUSTED.format(n=self._max_repairs)
        logger.info(
            "pipeline_correccion_agotada", execution_id=record.execution_id, max=self._max_repairs
        )
        record = replace(
            record,
            phases=pipeline_rules.skip_remaining(record.phases, after=PipelinePhaseName.QA),
        )
        record = self._finalize(record, PipelineStatus.FAILED, reason=detalle)
        raise _Halt(record, ExecutionStatus.FAILED)

    def _repair_developer(
        self,
        prep: _Prepared,
        record: PipelineRun,
        requested_by: str,
        attempt: int,
        failures_text: str,
    ) -> tuple[PipelineRun, AgentRunRecord]:
        ronda = record.repairs[-1]
        record, ronda = self._start_round_phase(record, ronda, PipelinePhaseName.DEVELOPER)

        prompt = agent_prompt.build_repair_prompt(
            project_key=prep.project.key,
            branch=prep.execution.branch.value,
            steps=prep.execution.steps,
            description=prep.description,
            failures=failures_text,
        )
        invocacion = replace(prep.invocation, prompt=prompt)
        run_request_id = f"pipeline--{prep.execution.execution_id.value}--repair-{attempt}"
        run = self._run_developer(
            prep, requested_by, invocation=invocacion, run_request_id=run_request_id
        )
        ronda = replace(ronda, developer_agent_run_id=run.agent_run_id.value, changes=run.changes)
        record = self._update_round(record, ronda)

        if run.status is AgentRunStatus.TIMED_OUT:
            record, ronda = self._end_round_phase(
                record,
                ronda,
                PipelinePhaseName.DEVELOPER,
                PipelinePhaseStatus.FAILED,
                detail=DEVELOPER_TIMED_OUT,
            )
            raise self._halt_round(record, PipelinePhaseName.DEVELOPER, DEVELOPER_TIMED_OUT)
        if run.status is AgentRunStatus.FAILED:
            detalle = (
                DEVELOPER_USAGE_LIMIT
                if agent_run_rules.indicates_usage_limit(run.output.stdout)
                else DEVELOPER_FAILED
            )
            record, ronda = self._end_round_phase(
                record,
                ronda,
                PipelinePhaseName.DEVELOPER,
                PipelinePhaseStatus.FAILED,
                detail=detalle,
            )
            raise self._halt_round(record, PipelinePhaseName.DEVELOPER, detalle)

        record, ronda = self._end_round_phase(
            record, ronda, PipelinePhaseName.DEVELOPER, PipelinePhaseStatus.SUCCEEDED
        )
        return record, run

    async def _repair_security(
        self, prep: _Prepared, record: PipelineRun, execution: ExecutionRecord
    ) -> PipelineRun:
        ronda = record.repairs[-1]
        record, ronda = self._start_round_phase(record, ronda, PipelinePhaseName.SECURITY)

        diff = self._diff_reader.diff(prep.workspace.path)
        if diff is None:
            record, ronda = self._end_round_phase(
                record,
                ronda,
                PipelinePhaseName.SECURITY,
                PipelinePhaseStatus.FAILED,
                detail=DIFF_UNAVAILABLE,
            )
            raise self._halt_round(record, PipelinePhaseName.SECURITY, DIFF_UNAVAILABLE)

        contexto = RoleAgentContext(
            request=WorkRequest(
                id=execution.work_request_id,
                description=prep.description,
                project_hint=prep.project_hint,
            ),
            project=prep.project.key,
            diff=diff.diff,
        )
        try:
            verdict = await self._security.run(contexto)
        except RoleAgentError as exc:
            detalle = str(exc)
            record, ronda = self._end_round_phase(
                record,
                ronda,
                PipelinePhaseName.SECURITY,
                PipelinePhaseStatus.FAILED,
                detail=detalle,
            )
            raise self._halt_round(record, PipelinePhaseName.SECURITY, detalle) from exc

        outcome = _to_security_outcome(verdict)
        ronda = replace(ronda, security=outcome)
        record = self._update_round(record, ronda)

        if verdict.blocks_delivery:
            # Un veto en corrección es una parada definitiva, exactamente igual que
            # en la ronda inicial: un veto NUNCA entra al bucle (ADR 0015). El nivel
            # superior refleja el veto vinculante para que el registro sea coherente.
            record, ronda = self._end_round_phase(
                record,
                ronda,
                PipelinePhaseName.SECURITY,
                PipelinePhaseStatus.VETOED,
                detail=SECURITY_VETO,
            )
            ronda = replace(
                ronda,
                phases=pipeline_rules.skip_remaining(
                    ronda.phases, after=PipelinePhaseName.SECURITY
                ),
            )
            record = replace(
                record,
                repairs=record.repairs[:-1] + (ronda,),
                security=outcome,
                phases=pipeline_rules.skip_remaining(record.phases, after=PipelinePhaseName.QA),
            )
            record = self._finalize(record, PipelineStatus.SECURITY_VETOED, reason=SECURITY_VETO)
            raise _Halt(record, ExecutionStatus.SECURITY_VETOED)

        record, ronda = self._end_round_phase(
            record, ronda, PipelinePhaseName.SECURITY, PipelinePhaseStatus.SUCCEEDED
        )
        return record

    def _repair_verify_qa(
        self, prep: _Prepared, record: PipelineRun
    ) -> tuple[PipelineRun, bool, tuple[tuple[str, CommandOutput], ...]]:
        ronda = record.repairs[-1]
        record, ronda = self._start_round_phase(record, ronda, PipelinePhaseName.VERIFICATIONS)

        fallo_prep, resultados, fallos = self._run_verifications(prep)
        if fallo_prep is not None:
            record, ronda = self._end_round_phase(
                record,
                ronda,
                PipelinePhaseName.VERIFICATIONS,
                PipelinePhaseStatus.FAILED,
                detail=PREPARATION_FAILED + " (" + fallo_prep.value + ")",
            )
            raise self._halt_round(record, PipelinePhaseName.VERIFICATIONS, PREPARATION_FAILED)

        ronda = replace(ronda, verifications=resultados)
        record = self._update_round(record, ronda)
        record, ronda = self._end_round_phase(
            record, ronda, PipelinePhaseName.VERIFICATIONS, PipelinePhaseStatus.SUCCEEDED
        )

        record, ronda = self._start_round_phase(record, ronda, PipelinePhaseName.QA)
        if pipeline_rules.qa_passed(ronda.verifications):
            record, ronda = self._end_round_phase(
                record, ronda, PipelinePhaseName.QA, PipelinePhaseStatus.SUCCEEDED
            )
            return record, True, ()

        fallidas = ", ".join(pipeline_rules.failed_verifications(ronda.verifications))
        detalle = f"{QA_FAILED} ({fallidas})" if fallidas else QA_FAILED
        record, ronda = self._end_round_phase(
            record, ronda, PipelinePhaseName.QA, PipelinePhaseStatus.FAILED, detail=detalle
        )
        return record, False, fallos

    # --- Fases de una ronda de corrección: escriben en la última RepairRound --

    def _update_round(self, record: PipelineRun, ronda: RepairRound) -> PipelineRun:
        """Reemplaza la última ronda por `ronda` y persiste."""
        actualizado = replace(
            record, repairs=record.repairs[:-1] + (ronda,), updated_at=datetime.now(UTC)
        )
        self._pipelines.update(actualizado)
        return actualizado

    def _start_round_phase(
        self, record: PipelineRun, ronda: RepairRound, name: PipelinePhaseName
    ) -> tuple[PipelineRun, RepairRound]:
        ahora = datetime.now(UTC)
        ronda = replace(
            ronda,
            phases=pipeline_rules.with_phase(
                ronda.phases, name, PipelinePhaseStatus.RUNNING, started_at=ahora
            ),
        )
        return self._update_round(record, ronda), ronda

    def _end_round_phase(
        self,
        record: PipelineRun,
        ronda: RepairRound,
        name: PipelinePhaseName,
        status: PipelinePhaseStatus,
        *,
        detail: str | None = None,
    ) -> tuple[PipelineRun, RepairRound]:
        ahora = datetime.now(UTC)
        ronda = replace(
            ronda,
            phases=pipeline_rules.with_phase(
                ronda.phases, name, status, detail=detail, finished_at=ahora
            ),
        )
        return self._update_round(record, ronda), ronda

    def _halt_round(self, record: PipelineRun, after: PipelinePhaseName, reason: str) -> _Halt:
        """`_Halt` de un fallo dentro de una ronda: cierra la ronda y el pipeline.

        Marca `skipped` lo que quede de la ronda y las fases de cierre del nivel
        superior (revisor, entrega), y termina el pipeline en `failed` con el
        historial de intentos intacto.
        """
        ronda = replace(
            record.repairs[-1],
            phases=pipeline_rules.skip_remaining(record.repairs[-1].phases, after=after),
        )
        record = replace(
            record,
            repairs=record.repairs[:-1] + (ronda,),
            phases=pipeline_rules.skip_remaining(record.phases, after=PipelinePhaseName.QA),
        )
        record = self._finalize(record, PipelineStatus.FAILED, reason=reason)
        return _Halt(record, ExecutionStatus.FAILED)

    # --- Manejo del registro y de la ejecución ------------------------------

    def _start_phase(self, record: PipelineRun, name: PipelinePhaseName) -> PipelineRun:
        ahora = datetime.now(UTC)
        phases = pipeline_rules.with_phase(
            record.phases, name, PipelinePhaseStatus.RUNNING, started_at=ahora
        )
        actualizado = replace(record, phases=phases, updated_at=ahora)
        self._pipelines.update(actualizado)
        return actualizado

    def _end_phase(
        self,
        record: PipelineRun,
        name: PipelinePhaseName,
        status: PipelinePhaseStatus,
        *,
        detail: str | None = None,
    ) -> PipelineRun:
        ahora = datetime.now(UTC)
        phases = pipeline_rules.with_phase(
            record.phases, name, status, detail=detail, finished_at=ahora
        )
        actualizado = replace(record, phases=phases, updated_at=ahora)
        self._pipelines.update(actualizado)
        return actualizado

    def _halt(self, record: PipelineRun, after: PipelinePhaseName, reason: str) -> _Halt:
        """Construye el `_Halt` de un fallo: marca el resto `skipped` y termina FAILED."""
        record = replace(record, phases=pipeline_rules.skip_remaining(record.phases, after=after))
        record = self._finalize(record, PipelineStatus.FAILED, reason=reason)
        return _Halt(record, ExecutionStatus.FAILED)

    def _finalize(
        self, record: PipelineRun, status: PipelineStatus, *, reason: str | None
    ) -> PipelineRun:
        ahora = datetime.now(UTC)
        # Un veto ya marcó su fase VETOED; un fallo, sus fases skipped. Aquí solo
        # se cierra el registro global.
        return replace(
            record,
            status=status,
            failure_reason=reason if status is not PipelineStatus.AWAITING_APPROVAL else None,
            finished_at=ahora,
            updated_at=ahora,
        )

    def _succeed(self, record: PipelineRun, execution: ExecutionRecord) -> None:
        terminado = self._finalize(record, PipelineStatus.AWAITING_APPROVAL, reason=None)
        self._pipelines.update(terminado)
        self._transition(execution, ExecutionStatus.AWAITING_APPROVAL, reason=None)
        logger.info("pipeline_completado", execution_id=record.execution_id)

    def _transition(
        self, execution: ExecutionRecord, destino: ExecutionStatus, *, reason: str | None
    ) -> ExecutionRecord:
        """Transiciona la ejecución validando contra la tabla del motor (ADR 0008)."""
        if not execution_rules.can_transition(execution.status, destino):
            raise DomainValidationError(
                f"Transición no permitida: {execution.status.value} -> {destino.value}."
            )
        actualizado = replace(
            execution,
            status=destino,
            failure_reason=reason if reason is not None else execution.failure_reason,
            updated_at=datetime.now(UTC),
        )
        self._executions.update(actualizado)
        return actualizado


def _approved_research_text(record: PipelineRun) -> str | None:
    """El informe aprobado, renderizado para viajar en prompts, o `None`.

    Solo un informe APROBADO viaja: uno saltado o pendiente no alimenta a nadie.
    """
    research = record.research
    if (
        research is None
        or research.status is not ResearchStatus.APPROVED
        or research.approved_round is None
    ):
        return None
    ronda = research.rounds[research.approved_round - 1]
    return research_safety.render_report(ronda.report)


def _research_summary(record: PipelineRun) -> str | None:
    """Resumen de la fase de investigación para el revisor (ADR 0020), o `None`."""
    research = record.research
    if research is None:
        return None
    if research.status is ResearchStatus.APPROVED and research.approved_round is not None:
        ronda = research.rounds[research.approved_round - 1]
        detalle = f"{len(ronda.report.findings)} hallazgos"
        if ronda.report.used_web_search:
            detalle += f", {ronda.report.queries_used} búsquedas web"
        else:
            detalle += ", sin búsqueda web"
        return f"Investigación aprobada en la ronda {research.approved_round} ({detalle})."
    if research.status is ResearchStatus.SKIPPED:
        return "La fase de investigación se saltó: se implementó sin informe."
    return None


def _design_summary(record: PipelineRun) -> str | None:
    """Resumen del diseño para el revisor (ADR 0019), o `None` si no hubo diseño."""
    design = record.design
    if design is None:
        return None
    if design.status is DesignStatus.APPROVED and design.approved_round is not None:
        return f"Diseño aprobado en la ronda {design.approved_round}."
    if design.status is DesignStatus.SKIPPED:
        return "La fase de diseño se saltó: se implementó sin mockup."
    return None


def _to_security_outcome(verdict: SecurityVerdict) -> SecurityOutcome:
    """Traduce el veredicto tipado del agente al registro persistible del pipeline."""
    return SecurityOutcome(
        decision=("veto" if verdict.decision is SecurityDecision.VETO else "approve"),
        findings=tuple(
            SecurityFindingRecord(kind=f.kind.value, detail=f.detail) for f in verdict.findings
        ),
    )


# --- Reconciliación tras un reinicio ---------------------------------------


def reconcile_interrupted_pipelines(
    executions: ExecutionRegistry,
    pipelines: PipelineRegistry,
    now: datetime,
) -> int:
    """Deja en `failed` limpio los pipelines que un reinicio interrumpió (ADR 0014).

    Un proceso nuevo significa que cualquier pipeline que figurara `running` murió
    con el proceso anterior: su hilo no sobrevive, y el bloqueo de fichero que
    sostenía quedó huérfano (no se borra aquí: eso lo decide una persona, ADR 0009).
    Se recorren las ejecuciones en `running_pipeline`, se transicionan a `failed`
    con motivo auditable, y su registro de pipeline se cierra marcando la fase que
    quedó en curso. La reanudación segura no es viable con este diseño (ver ADR
    0014), así que se falla limpio en lugar de reintentar a ciegas.

    Devuelve cuántas ejecuciones se reconciliaron. Es idempotente: una ejecución
    ya terminal no se toca.
    """
    reconciliadas = 0
    for ejecucion in executions.list_all():
        if ejecucion.status is not ExecutionStatus.RUNNING_PIPELINE:
            continue

        if execution_rules.can_transition(ejecucion.status, ExecutionStatus.FAILED):
            executions.update(
                replace(
                    ejecucion,
                    status=ExecutionStatus.FAILED,
                    failure_reason=PIPELINE_INTERRUPTED,
                    updated_at=now,
                )
            )

        registro = pipelines.get(ejecucion.execution_id.value)
        if registro is not None and registro.status is PipelineStatus.RUNNING:
            phases = registro.phases
            en_curso = next(
                (p.name for p in phases if p.status is PipelinePhaseStatus.RUNNING), None
            )
            if en_curso is not None:
                phases = pipeline_rules.with_phase(
                    phases,
                    en_curso,
                    PipelinePhaseStatus.FAILED,
                    detail=PIPELINE_INTERRUPTED,
                    finished_at=now,
                )
                phases = pipeline_rules.skip_remaining(phases, after=en_curso)
            # Una interrupción a mitad de una ronda de corrección deja su fase en
            # curso: se cierra igual que la del nivel superior (ADR 0015).
            repairs = _close_interrupted_repairs(registro.repairs, now)
            pipelines.update(
                replace(
                    registro,
                    status=PipelineStatus.FAILED,
                    phases=phases,
                    repairs=repairs,
                    failure_reason=PIPELINE_INTERRUPTED,
                    finished_at=now,
                    updated_at=now,
                )
            )
        reconciliadas += 1

    if reconciliadas:
        logger.info("pipelines_reconciliados", count=reconciliadas)
    return reconciliadas


def _close_interrupted_repairs(
    repairs: tuple[RepairRound, ...], now: datetime
) -> tuple[RepairRound, ...]:
    """Cierra la fase en curso de la última ronda de corrección tras un reinicio."""
    if not repairs:
        return repairs
    ultima = repairs[-1]
    en_curso = next(
        (p.name for p in ultima.phases if p.status is PipelinePhaseStatus.RUNNING), None
    )
    if en_curso is None:
        return repairs
    phases = pipeline_rules.with_phase(
        ultima.phases,
        en_curso,
        PipelinePhaseStatus.FAILED,
        detail=PIPELINE_INTERRUPTED,
        finished_at=now,
    )
    phases = pipeline_rules.skip_remaining(phases, after=en_curso)
    return repairs[:-1] + (replace(ultima, phases=phases),)
