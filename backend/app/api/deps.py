"""Dependencias de FastAPI.

Los objetos se construyen una vez al crear la aplicación y se guardan en
app.state; aquí solo se recuperan. Así los routers dependen de puertos, no de
adaptadores.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Request

from app.api.v1.project_creation_schemas import NewProjectConfigResponse
from app.application.use_cases.agent_run_commands import RunClaudeAgent
from app.application.use_cases.agent_run_queries import GetAgentRun, ListAgentRuns
from app.application.use_cases.ai_provider_commands import (
    RemoveAIProviderCredential,
    SetAIProviderCredential,
    TestAIProviderConnection,
    UpdateAIProviderSettings,
)
from app.application.use_cases.ai_provider_queries import GetAIProvider, ListAIProviders
from app.application.use_cases.command_run_commands import RunCommand
from app.application.use_cases.command_run_queries import GetCommandRun, ListCommandRuns
from app.application.use_cases.delivery_commands import PublishExecution
from app.application.use_cases.deploy_commands import (
    ApproveDelivery,
    RejectDelivery,
    StartDeploy,
)
from app.application.use_cases.deploy_queries import GetDeploy
from app.application.use_cases.execution_commands import (
    ApproveExecution,
    CancelExecution,
    CreateExecution,
    PrepareExecution,
)
from app.application.use_cases.execution_queries import GetExecution, ListExecutions
from app.application.use_cases.pipeline_commands import RunPipeline
from app.application.use_cases.pipeline_delivery import PipelineDeliveryRunner
from app.application.use_cases.pipeline_design import DesignRoundRunner
from app.application.use_cases.pipeline_developer import DeveloperRunner
from app.application.use_cases.pipeline_queries import GetPipeline
from app.application.use_cases.pipeline_research import ResearchRoundRunner
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.application.use_cases.pr_review_commands import GeneratePullRequestReview
from app.application.use_cases.pr_review_queries import GetPullRequestReview
from app.application.use_cases.project_creation_commands import (
    CreateProject,
    ListProjectCreations,
)
from app.application.use_cases.project_queries import (
    GetProject,
    GetProjectCommands,
    GetRepositoryStatus,
    ListProjects,
)
from app.application.use_cases.provider_model_queries import ListProviderModels
from app.application.use_cases.refine_request import RefineRequest
from app.application.use_cases.resolve_block import ApplyResolution, ResolveBlock
from app.application.use_cases.run_status_queries import GetExecutionRunStatus
from app.application.use_cases.team_commands import ReassignTeamMember
from app.application.use_cases.team_queries import ListTeam
from app.application.use_cases.workspace_commands import CreateWorkspace, RemoveWorkspace
from app.application.use_cases.workspace_queries import GetWorkspace, ListWorkspaces
from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.core.logging import get_logger
from app.domain.ports.agent_executor import AgentExecutor
from app.domain.ports.agent_run_registry import AgentRunRegistry
from app.domain.ports.ai_provider_audit_log import AIProviderAuditLog
from app.domain.ports.ai_provider_connection_tester import ProviderConnectionTester
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.background_runner import BackgroundRunner
from app.domain.ports.command_executor import CommandExecutor
from app.domain.ports.command_lock import CommandLock
from app.domain.ports.command_run_registry import CommandRunRegistry
from app.domain.ports.credential_vault import CredentialVault
from app.domain.ports.delivery_progress import DeliveryProgress
from app.domain.ports.delivery_registry import DeliveryRegistry
from app.domain.ports.deploy_ports import DeployTrigger
from app.domain.ports.deploy_registry import DeployRegistry
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.git_provider import GitProvider
from app.domain.ports.git_publisher import GitPublisher
from app.domain.ports.governance_audit_log import GovernanceAuditLog
from app.domain.ports.llm_provider import LLMProvider
from app.domain.ports.pipeline_registry import PipelineRegistry
from app.domain.ports.pr_diff_reader import PullRequestDiffReader
from app.domain.ports.pr_review_registry import PullRequestReviewRegistry
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.project_creation_registry import ProjectCreationRegistry
from app.domain.ports.project_docs_reader import ProjectDocsReader
from app.domain.ports.project_scaffolder import ProjectScaffolder
from app.domain.ports.provider_model_catalog import ProviderModelCatalog
from app.domain.ports.report_store import ReportStore
from app.domain.ports.repository_inspector import RepositoryInspector
from app.domain.ports.team_roster import TeamRoster
from app.domain.ports.workspace_change_inspector import WorkspaceChangeInspector
from app.domain.ports.workspace_diff_reader import WorkspaceDiffReader
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.infrastructure.config_files.yaml_agent_catalog import YamlAgentCatalog
from app.infrastructure.config_files.yaml_team_roster import YamlTeamRoster
from app.infrastructure.deploy.adapters import SystemctlDeployTrigger
from app.infrastructure.llm.resolver import ProviderResolver
from app.infrastructure.llm.role_agent_factory import RoleAgents, build_role_agents

logger = get_logger(__name__)

AGENT_NOT_CONFIGURED = (
    "El adaptador de Claude Code no está configurado en esta instancia. "
    "Contacta con un administrador."
)

DELIVERY_NOT_CONFIGURED = (
    "La entrega (commit, push y Pull Request) no está activada en esta instancia. "
    "Contacta con un administrador."
)

BACKGROUND_NOT_CONFIGURED = (
    "El lanzamiento en segundo plano no está activado en esta instancia. "
    "Contacta con un administrador."
)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_project_catalog(request: Request) -> ProjectCatalog:
    return request.app.state.project_catalog  # type: ignore[no-any-return]


def get_repository_inspector(request: Request) -> RepositoryInspector:
    return request.app.state.repository_inspector  # type: ignore[no-any-return]


def get_list_projects(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> ListProjects:
    return ListProjects(catalog)


def get_project(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> GetProject:
    return GetProject(catalog)


def get_repository_status(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    inspector: Annotated[RepositoryInspector, Depends(get_repository_inspector)],
) -> GetRepositoryStatus:
    return GetRepositoryStatus(catalog, inspector)


def get_project_commands(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> GetProjectCommands:
    return GetProjectCommands(catalog)


def get_project_scaffolder(request: Request) -> ProjectScaffolder:
    return request.app.state.project_scaffolder  # type: ignore[no-any-return]


def get_project_creation_registry(request: Request) -> ProjectCreationRegistry:
    return request.app.state.project_creation_registry  # type: ignore[no-any-return]


def get_list_project_creations(
    registry: Annotated[ProjectCreationRegistry, Depends(get_project_creation_registry)],
) -> ListProjectCreations:
    return ListProjectCreations(registry)


def get_create_project(
    scaffolder: Annotated[ProjectScaffolder, Depends(get_project_scaffolder)],
    provider: Annotated[GitProvider, Depends(get_git_provider)],
    registry: Annotated[ProjectCreationRegistry, Depends(get_project_creation_registry)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CreateProject:
    """El propietario del repositorio es configuración de solo lectura del cofre
    (`AFA_NEW_PROJECT_REPO_OWNER`). Sin declarar, el caso de uso igualmente se
    construye: `CreateProject` degrada la creación del repositorio remoto a un
    aviso (ver `project_creation_commands.py`), nunca bloquea el scaffold local.
    """
    return CreateProject(
        scaffolder, provider, registry, repo_owner=settings.new_project_repo_owner or ""
    )


def get_new_project_config(
    settings: Annotated[Settings, Depends(get_settings)],
) -> NewProjectConfigResponse:
    return NewProjectConfigResponse(
        repository_creation_available=(
            settings.delivery_enabled and settings.new_project_repo_owner is not None
        ),
        repo_owner=settings.new_project_repo_owner,
        default_python_version="3.12",
        default_node_version="22",
    )


def get_plan_work_request(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> PlanWorkRequest:
    return PlanWorkRequest(catalog)


def get_refine_request(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    role_agents: Annotated[RoleAgents, Depends(get_role_agents)],
) -> RefineRequest:
    """Refinamiento con el CTO. Se construye siempre, configurado o no el proveedor.

    Igual que el resto de agentes de rol, el CTO se cablea con el proxy perezoso
    del resolver: sin credencial, resuelve al stub y `refine` falla ruidosamente.
    El endpoint traduce ese fallo en la degradación a planificar directo, así que
    aquí no hay ningún interruptor que comprobar.
    """
    return RefineRequest(catalog, role_agents.cto)


def get_governance_audit_log(request: Request) -> GovernanceAuditLog:
    return request.app.state.governance_audit_log  # type: ignore[no-any-return]


def get_resolve_block(
    planner: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
    role_agents: Annotated[RoleAgents, Depends(get_role_agents)],
    audit: Annotated[GovernanceAuditLog, Depends(get_governance_audit_log)],
) -> ResolveBlock:
    """Resolución asistida (ADR 0016). El agente de seguridad implementa el
    `BlockResolver`; sin proveedor, `resolve_block` falla y el caso de uso degrada
    a una resolución determinista, así que aquí no hay interruptor que comprobar."""
    return ResolveBlock(planner, role_agents.security, audit)


def get_apply_resolution(
    planner: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
    audit: Annotated[GovernanceAuditLog, Depends(get_governance_audit_log)],
) -> ApplyResolution:
    return ApplyResolution(planner, audit)


# --- Workspaces ------------------------------------------------------------


def get_workspace_git(request: Request) -> WorkspaceGit:
    return request.app.state.workspace_git  # type: ignore[no-any-return]


def get_workspace_registry(request: Request) -> WorkspaceRegistry:
    return request.app.state.workspace_registry  # type: ignore[no-any-return]


def get_create_workspace(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    registry: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
) -> CreateWorkspace:
    return CreateWorkspace(catalog, git, registry)


def get_remove_workspace(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    registry: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
) -> RemoveWorkspace:
    return RemoveWorkspace(catalog, git, registry)


def get_list_workspaces(
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    registry: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
) -> ListWorkspaces:
    return ListWorkspaces(git, registry)


def get_workspace(
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    registry: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
) -> GetWorkspace:
    return GetWorkspace(git, registry)


# --- Ejecuciones -----------------------------------------------------------


def get_execution_registry(request: Request) -> ExecutionRegistry:
    return request.app.state.execution_registry  # type: ignore[no-any-return]


def get_create_execution(
    registry: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    planner: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
) -> CreateExecution:
    return CreateExecution(registry, planner)


def get_approve_execution(
    registry: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
) -> ApproveExecution:
    return ApproveExecution(registry)


def get_prepare_execution(
    registry: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    create_workspace: Annotated[CreateWorkspace, Depends(get_create_workspace)],
) -> PrepareExecution:
    return PrepareExecution(registry, create_workspace)


def get_cancel_execution(
    registry: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
) -> CancelExecution:
    return CancelExecution(registry)


def get_list_executions(
    registry: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
) -> ListExecutions:
    return ListExecutions(registry)


def get_execution(
    registry: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
) -> GetExecution:
    return GetExecution(registry)


# --- Ejecuciones de comando -------------------------------------------------


def get_command_run_registry(request: Request) -> CommandRunRegistry:
    return request.app.state.command_run_registry  # type: ignore[no-any-return]


def get_command_executor(request: Request) -> CommandExecutor:
    return request.app.state.command_executor  # type: ignore[no-any-return]


def get_command_lock(request: Request) -> CommandLock:
    return request.app.state.command_lock  # type: ignore[no-any-return]


def get_run_command(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    workspaces: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    runs: Annotated[CommandRunRegistry, Depends(get_command_run_registry)],
    executor: Annotated[CommandExecutor, Depends(get_command_executor)],
    lock: Annotated[CommandLock, Depends(get_command_lock)],
) -> RunCommand:
    return RunCommand(catalog, executions, workspaces, git, runs, executor, lock)


def get_list_command_runs(
    registry: Annotated[CommandRunRegistry, Depends(get_command_run_registry)],
) -> ListCommandRuns:
    return ListCommandRuns(registry)


def get_command_run(
    registry: Annotated[CommandRunRegistry, Depends(get_command_run_registry)],
) -> GetCommandRun:
    return GetCommandRun(registry)


# --- Ejecuciones de agente --------------------------------------------------


def get_agent_run_registry(request: Request) -> AgentRunRegistry:
    return request.app.state.agent_run_registry  # type: ignore[no-any-return]


def get_agent_executor(request: Request) -> AgentExecutor:
    return request.app.state.agent_executor  # type: ignore[no-any-return]


def get_workspace_change_inspector(request: Request) -> WorkspaceChangeInspector:
    return request.app.state.workspace_change_inspector  # type: ignore[no-any-return]


def get_run_claude_agent(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    workspaces: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    runs: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
    executor: Annotated[AgentExecutor, Depends(get_agent_executor)],
    lock: Annotated[CommandLock, Depends(get_command_lock)],
    planner: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
    changes: Annotated[WorkspaceChangeInspector, Depends(get_workspace_change_inspector)],
    roster: Annotated[TeamRoster, Depends(get_team_roster)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RunClaudeAgent:
    """Construye el caso de uso, o rechaza si el adaptador no está configurado.

    Sin `AFA_CLAUDE_BINARY_PATH` no hay nada que lanzar. Se responde 409 aquí, y
    no un 500 más adentro: no está configurado es un estado del sistema, no un
    fallo. El mensaje no dice qué ruta falta ni dónde debería estar.
    """
    if settings.claude_binary_path is None:
        raise ConflictError(AGENT_NOT_CONFIGURED)

    return RunClaudeAgent(
        catalog,
        executions,
        workspaces,
        git,
        runs,
        executor,
        # El MISMO bloqueo que el Command Runner, a propósito: así un comando del
        # catálogo y un agente no pueden trabajar a la vez sobre el workspace.
        lock,
        planner,
        changes,
        binary_path=str(settings.claude_binary_path),
        timeout_seconds=settings.agent_timeout_seconds,
        max_budget_usd=settings.agent_max_budget_usd,
        team_roster=roster,
    )


def get_list_agent_runs(
    registry: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
) -> ListAgentRuns:
    return ListAgentRuns(registry)


def get_agent_run(
    registry: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
) -> GetAgentRun:
    return GetAgentRun(registry)


# --- Ejecuciones en segundo plano (fase 1) ----------------------------------


def get_background_runner(request: Request) -> BackgroundRunner:
    return request.app.state.background_runner  # type: ignore[no-any-return]


def get_delivery_registry(request: Request) -> DeliveryRegistry:
    return request.app.state.delivery_registry  # type: ignore[no-any-return]


def get_delivery_progress(request: Request) -> DeliveryProgress:
    return request.app.state.delivery_progress  # type: ignore[no-any-return]


def _build_auto_delivery(app: FastAPI) -> Callable[[str, str], None]:
    """Construye la entrega automática que se dispara al terminar el agente.

    Captura `app`, no la petición que lanzó el agente: para cuando esto se
    invoca, esa petición ya respondió hace rato. `app.state` sigue siendo
    válido porque vive con la aplicación, no con la petición.

    Si la entrega no está activada, no hace nada: el agente sigue quedando
    `succeeded` con sus cambios en el workspace, exactamente igual que si la
    entrega automática no existiera. Un fallo de la entrega en sí (verificación,
    commit, push o Pull Request) se registra en `DeliveryRegistry` — no aquí —
    y se puede reintentar a mano con `POST /executions/{id}/delivery`.
    """

    def deliver(execution_id: str, requested_by: str) -> None:
        settings: Settings = app.state.settings
        if not settings.delivery_enabled:
            return

        publish = PublishExecution(
            app.state.project_catalog,
            app.state.execution_registry,
            app.state.workspace_registry,
            app.state.workspace_git,
            app.state.agent_run_registry,
            app.state.git_publisher,
            app.state.git_provider,
            app.state.command_lock,
            app.state.command_executor,
            diff_reader=app.state.pr_diff_reader,
            reviewer=GeneratePullRequestReview(
                app.state.llm_provider,
                app.state.pr_review_registry,
                model=settings.openai_review_model,
            ),
            deliveries=app.state.delivery_registry,
            progress=app.state.delivery_progress,
        )
        try:
            asyncio.run(publish.execute(execution_id, requested_by=requested_by))
        except Exception:
            # ConflictError (nada que entregar, gating de aprobación...) o
            # cualquier otro fallo: no hay nadie escuchando esta llamada, así
            # que el rastro es el log. El estado de la ejecución y del agente
            # ya quedaron guardados; la entrega se puede reintentar a mano.
            logger.exception("entrega_automatica_no_se_pudo_iniciar", execution_id=execution_id)

    return deliver


def get_run_claude_agent_in_background(
    request: Request,
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    workspaces: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    runs: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
    executor: Annotated[AgentExecutor, Depends(get_agent_executor)],
    lock: Annotated[CommandLock, Depends(get_command_lock)],
    planner: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
    changes: Annotated[WorkspaceChangeInspector, Depends(get_workspace_change_inspector)],
    background: Annotated[BackgroundRunner, Depends(get_background_runner)],
    roster: Annotated[TeamRoster, Depends(get_team_roster)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RunClaudeAgent:
    """Construye el caso de uso configurado para `start()`.

    Rechaza igual que `get_run_claude_agent` si no hay binario de Claude, y
    además si el lanzamiento en segundo plano no está activado
    (`AFA_BACKGROUND_EXECUTION_ENABLED`): son dos interruptores independientes,
    y los dos deben estar en marcha para poder lanzar algo por esta vía.
    """
    if settings.claude_binary_path is None:
        raise ConflictError(AGENT_NOT_CONFIGURED)
    if not settings.background_execution_enabled:
        raise ConflictError(BACKGROUND_NOT_CONFIGURED)

    return RunClaudeAgent(
        catalog,
        executions,
        workspaces,
        git,
        runs,
        executor,
        lock,
        planner,
        changes,
        binary_path=str(settings.claude_binary_path),
        timeout_seconds=settings.agent_timeout_seconds,
        max_budget_usd=settings.agent_max_budget_usd,
        background=background,
        on_success=_build_auto_delivery(request.app),
        team_roster=roster,
    )


def get_execution_run_status(
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    agent_runs: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
    deliveries: Annotated[DeliveryRegistry, Depends(get_delivery_registry)],
    progress: Annotated[DeliveryProgress, Depends(get_delivery_progress)],
) -> GetExecutionRunStatus:
    return GetExecutionRunStatus(executions, agent_runs, deliveries, progress)


# --- Pipeline del ciclo de vida completo (ADR 0014) -------------------------


def get_pipeline_registry(request: Request) -> PipelineRegistry:
    return request.app.state.pipeline_registry  # type: ignore[no-any-return]


def get_report_store(request: Request) -> ReportStore:
    return request.app.state.report_store  # type: ignore[no-any-return]


def get_workspace_diff_reader(request: Request) -> WorkspaceDiffReader:
    return request.app.state.workspace_diff_reader  # type: ignore[no-any-return]


def get_role_agents(request: Request) -> RoleAgents:
    return request.app.state.role_agents  # type: ignore[no-any-return]


def get_project_docs_reader(request: Request) -> ProjectDocsReader:
    return request.app.state.project_docs_reader  # type: ignore[no-any-return]


def _build_auto_publisher(app: FastAPI) -> Callable[[str, str], None]:
    """Construye la publicación automática (ADR 0022): la MISMA aprobación de
    un clic del ADR 0017 (fusionar el Pull Request y, en la fábrica,
    autodesplegar), invocada por el pipeline al terminar en verde una tarea
    con `auto_publish`. Captura `app`, no la petición, igual que
    `_build_auto_delivery`: para cuando corre, aquella petición ya respondió.
    """

    def publish(execution_id: str, approved_by: str) -> None:
        settings: Settings = app.state.settings
        approve = ApproveDelivery(
            app.state.execution_registry,
            app.state.pipeline_registry,
            app.state.project_catalog,
            app.state.git_provider,
            app.state.governance_audit_log,
            app.state.deploy_registry,
            SystemctlDeployTrigger(
                sudo_binary=settings.deploy_sudo_binary,
                systemctl_binary=settings.deploy_systemctl_binary,
                unit=settings.deploy_trigger_unit,
            ),
            lambda: datetime.now(UTC),
            merge_method=settings.delivery_merge_method,
        )
        asyncio.run(approve.execute(execution_id, approved_by=approved_by))

    return publish


def get_run_pipeline(
    request: Request,
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    workspaces: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    agent_executor: Annotated[AgentExecutor, Depends(get_agent_executor)],
    command_executor: Annotated[CommandExecutor, Depends(get_command_executor)],
    change_inspector: Annotated[WorkspaceChangeInspector, Depends(get_workspace_change_inspector)],
    diff_reader: Annotated[WorkspaceDiffReader, Depends(get_workspace_diff_reader)],
    role_agents: Annotated[RoleAgents, Depends(get_role_agents)],
    publisher: Annotated[GitPublisher, Depends(get_git_publisher)],
    provider: Annotated[GitProvider, Depends(get_git_provider)],
    lock: Annotated[CommandLock, Depends(get_command_lock)],
    agent_runs: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
    pipelines: Annotated[PipelineRegistry, Depends(get_pipeline_registry)],
    report_store: Annotated[ReportStore, Depends(get_report_store)],
    planner: Annotated[PlanWorkRequest, Depends(get_plan_work_request)],
    background: Annotated[BackgroundRunner, Depends(get_background_runner)],
    docs_reader: Annotated[ProjectDocsReader, Depends(get_project_docs_reader)],
    roster: Annotated[TeamRoster, Depends(get_team_roster)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RunPipeline:
    """Construye el caso de uso, o rechaza si el pipeline no puede operar.

    Necesita dos interruptores del sistema, igual que el lanzamiento del agente en
    segundo plano: el binario de Claude Code (sin él no hay developer que lanzar)
    y `AFA_BACKGROUND_EXECUTION_ENABLED` (el pipeline corre en background). La
    entrega dentro del pipeline la sigue gobernando `AFA_DELIVERY_ENABLED` aparte:
    desactivada, el pipeline termina en `awaiting_approval` sin efectos externos.
    """
    if settings.claude_binary_path is None:
        raise ConflictError(AGENT_NOT_CONFIGURED)
    if not settings.background_execution_enabled:
        raise ConflictError(BACKGROUND_NOT_CONFIGURED)

    return RunPipeline(
        catalog,
        executions,
        workspaces,
        git,
        # El developer (Claude Code) con su rastro de AgentRunRecord y los
        # límites por ronda de esta instancia.
        DeveloperRunner(
            agent_executor,
            change_inspector,
            agent_runs,
            binary_path=str(settings.claude_binary_path),
            # El plazo del pipeline, NO el síncrono: aquí nadie sostiene una
            # petición HTTP esperando a la ronda.
            timeout_seconds=settings.pipeline_agent_timeout_seconds,
            max_budget_usd=settings.agent_max_budget_usd,
        ),
        command_executor,
        diff_reader,
        role_agents.security,
        role_agents.reviewer,
        DesignRoundRunner(role_agents.designer, max_rounds=settings.max_design_rounds),
        PipelineDeliveryRunner(publisher, provider, enabled=settings.delivery_enabled),
        # El MISMO bloqueo por ejecución y global que el agente y el Command
        # Runner: el pipeline lo sostiene entero para no solaparse con ninguno.
        lock,
        pipelines,
        report_store,
        planner,
        background,
        max_repairs=settings.pipeline_max_repairs,
        # Fase de investigación (ADR 0020): el Investigador produce el informe y
        # el MISMO agente de seguridad lo audita (implementa `ResearchAuditor`).
        research=ResearchRoundRunner(
            role_agents.researcher,
            role_agents.security,
            docs_reader=docs_reader,
            max_rounds=settings.max_research_rounds,
        ),
        auto_publisher=_build_auto_publisher(request.app),
        team_roster=roster,
    )


def get_pipeline(
    pipelines: Annotated[PipelineRegistry, Depends(get_pipeline_registry)],
) -> GetPipeline:
    return GetPipeline(pipelines)


# --- Entrega / Pull Request -------------------------------------------------


def get_git_publisher(request: Request) -> GitPublisher:
    return request.app.state.git_publisher  # type: ignore[no-any-return]


def get_git_provider(request: Request) -> GitProvider:
    return request.app.state.git_provider  # type: ignore[no-any-return]


# --- Revisor automático de Pull Requests (IA) -------------------------------


def get_pr_review_registry(request: Request) -> PullRequestReviewRegistry:
    return request.app.state.pr_review_registry  # type: ignore[no-any-return]


def get_pr_diff_reader(request: Request) -> PullRequestDiffReader:
    return request.app.state.pr_diff_reader  # type: ignore[no-any-return]


def get_llm_provider(request: Request) -> LLMProvider:
    return request.app.state.llm_provider  # type: ignore[no-any-return]


def get_llm_resolver(request: Request) -> ProviderResolver:
    """Resuelve un proveedor de LLM por nombre ("anthropic", "openai", "kimi").

    Se monta siempre en el arranque (ver `app/main.py`). El proveedor de OpenAI
    que usa la revisión de Pull Requests sigue estando en `app.state.llm_provider`
    para no romper su cableado; este resolver es la vía nueva para elegir
    proveedor por nombre.
    """
    return request.app.state.llm_resolver  # type: ignore[no-any-return]


def get_generate_pull_request_review(
    provider: Annotated[LLMProvider, Depends(get_llm_provider)],
    registry: Annotated[PullRequestReviewRegistry, Depends(get_pr_review_registry)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> GeneratePullRequestReview:
    """Se construye siempre, activada o no la revisión.

    Con `AFA_PR_REVIEW_ENABLED` desactivado, `provider` es el STUB: llamarlo
    lanza `NotImplementedAdapterError`, y `PublishExecution` lo convierte en un
    aviso, nunca en el fracaso de una entrega ya completada.
    """
    return GeneratePullRequestReview(provider, registry, model=settings.openai_review_model)


def get_pull_request_review(
    registry: Annotated[PullRequestReviewRegistry, Depends(get_pr_review_registry)],
) -> GetPullRequestReview:
    return GetPullRequestReview(registry)


def get_publish_execution(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    workspaces: Annotated[WorkspaceRegistry, Depends(get_workspace_registry)],
    git: Annotated[WorkspaceGit, Depends(get_workspace_git)],
    agent_runs: Annotated[AgentRunRegistry, Depends(get_agent_run_registry)],
    publisher: Annotated[GitPublisher, Depends(get_git_publisher)],
    provider: Annotated[GitProvider, Depends(get_git_provider)],
    lock: Annotated[CommandLock, Depends(get_command_lock)],
    executor: Annotated[CommandExecutor, Depends(get_command_executor)],
    diff_reader: Annotated[PullRequestDiffReader, Depends(get_pr_diff_reader)],
    reviewer: Annotated[GeneratePullRequestReview, Depends(get_generate_pull_request_review)],
    deliveries: Annotated[DeliveryRegistry, Depends(get_delivery_registry)],
    progress: Annotated[DeliveryProgress, Depends(get_delivery_progress)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> PublishExecution:
    """Construye el caso de uso, o rechaza si la entrega no está activada.

    Igual que el adaptador de Claude sin su binario: sin `AFA_DELIVERY_ENABLED`
    no hay credenciales de GitHub preparadas y no hay nada que publicar. Se
    responde 409 aquí —no está activada es un estado del sistema, no un fallo— y
    el mensaje no dice qué falta configurar ni dónde.
    """
    if not settings.delivery_enabled:
        raise ConflictError(DELIVERY_NOT_CONFIGURED)

    return PublishExecution(
        catalog,
        executions,
        workspaces,
        git,
        agent_runs,
        publisher,
        provider,
        # El MISMO bloqueo por ejecución que el agente y el Command Runner: una
        # entrega no puede solaparse con ellos sobre el mismo workspace.
        lock,
        # El MISMO ejecutor que el Command Runner: la fase de verificación corre
        # los comandos del catálogo con las mismas garantías (sin shell, sin
        # comando libre, entorno mínimo).
        executor,
        # Revisor automático de Pull Requests: se ejecuta solo después de abrir
        # el Pull Request con éxito, y su fallo nunca hace fracasar la entrega
        # (ver `PublishExecution._maybe_generate_review`).
        diff_reader=diff_reader,
        reviewer=reviewer,
        deliveries=deliveries,
        progress=progress,
    )


# --- Proveedores de IA (administración) -------------------------------------


def get_ai_provider_registry(request: Request) -> AIProviderRegistry:
    return request.app.state.ai_provider_registry  # type: ignore[no-any-return]


def get_credential_vault(request: Request) -> CredentialVault:
    return request.app.state.credential_vault  # type: ignore[no-any-return]


def get_ai_provider_connection_tester(request: Request) -> ProviderConnectionTester:
    return request.app.state.ai_provider_connection_tester  # type: ignore[no-any-return]


def get_ai_provider_audit_log(request: Request) -> AIProviderAuditLog:
    return request.app.state.ai_provider_audit_log  # type: ignore[no-any-return]


def get_list_ai_providers(
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
) -> ListAIProviders:
    return ListAIProviders(registry, vault)


def get_get_ai_provider(
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
) -> GetAIProvider:
    return GetAIProvider(registry, vault)


def get_update_ai_provider_settings(
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
    audit_log: Annotated[AIProviderAuditLog, Depends(get_ai_provider_audit_log)],
) -> UpdateAIProviderSettings:
    return UpdateAIProviderSettings(registry, vault, audit_log)


def get_set_ai_provider_credential(
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
    audit_log: Annotated[AIProviderAuditLog, Depends(get_ai_provider_audit_log)],
) -> SetAIProviderCredential:
    return SetAIProviderCredential(registry, vault, audit_log)


def get_remove_ai_provider_credential(
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
    audit_log: Annotated[AIProviderAuditLog, Depends(get_ai_provider_audit_log)],
) -> RemoveAIProviderCredential:
    return RemoveAIProviderCredential(registry, vault, audit_log)


def get_test_ai_provider_connection(
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
    tester: Annotated[ProviderConnectionTester, Depends(get_ai_provider_connection_tester)],
    audit_log: Annotated[AIProviderAuditLog, Depends(get_ai_provider_audit_log)],
) -> TestAIProviderConnection:
    return TestAIProviderConnection(registry, vault, tester, audit_log)


# --- Aprobación de un clic y autodespliegue (ADR 0017) ----------------------


def get_deploy_registry(request: Request) -> DeployRegistry:
    return request.app.state.deploy_registry  # type: ignore[no-any-return]


def get_deploy_trigger(
    settings: Annotated[Settings, Depends(get_settings)],
) -> DeployTrigger:
    return SystemctlDeployTrigger(
        sudo_binary=settings.deploy_sudo_binary,
        systemctl_binary=settings.deploy_systemctl_binary,
        unit=settings.deploy_trigger_unit,
    )


def get_approve_delivery(
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    pipelines: Annotated[PipelineRegistry, Depends(get_pipeline_registry)],
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    provider: Annotated[GitProvider, Depends(get_git_provider)],
    audit: Annotated[GovernanceAuditLog, Depends(get_governance_audit_log)],
    deploys: Annotated[DeployRegistry, Depends(get_deploy_registry)],
    trigger: Annotated[DeployTrigger, Depends(get_deploy_trigger)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ApproveDelivery:
    return ApproveDelivery(
        executions,
        pipelines,
        catalog,
        provider,
        audit,
        deploys,
        trigger,
        lambda: datetime.now(UTC),
        merge_method=settings.delivery_merge_method,
    )


def get_reject_delivery(
    executions: Annotated[ExecutionRegistry, Depends(get_execution_registry)],
    pipelines: Annotated[PipelineRegistry, Depends(get_pipeline_registry)],
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    provider: Annotated[GitProvider, Depends(get_git_provider)],
    audit: Annotated[GovernanceAuditLog, Depends(get_governance_audit_log)],
) -> RejectDelivery:
    return RejectDelivery(
        executions, pipelines, catalog, provider, audit, lambda: datetime.now(UTC)
    )


def get_start_deploy(
    deploys: Annotated[DeployRegistry, Depends(get_deploy_registry)],
    trigger: Annotated[DeployTrigger, Depends(get_deploy_trigger)],
    audit: Annotated[GovernanceAuditLog, Depends(get_governance_audit_log)],
) -> StartDeploy:
    return StartDeploy(deploys, trigger, audit, lambda: datetime.now(UTC))


def get_deploy_queries(
    deploys: Annotated[DeployRegistry, Depends(get_deploy_registry)],
) -> GetDeploy:
    return GetDeploy(deploys)


# --- Plantilla de equipo editable (ADR 0018) --------------------------------


def get_agent_catalog(request: Request) -> YamlAgentCatalog:
    return request.app.state.agent_catalog  # type: ignore[no-any-return]


def _rebuild_role_agents(app: FastAPI) -> Callable[[], None]:
    """Reconstruye los agentes de rol tras recargar el catálogo (ADR 0018).

    Captura `app`, no la petición: la reasignación vive con la aplicación. Los
    agentes de rol sobre LLM (CTO, seguridad, revisor) se rehacen desde el
    catálogo ya recargado, con el mismo resolver perezoso, así que un cambio de
    proveedor/modelo surte efecto sin reiniciar.
    """

    def reload() -> None:
        settings: Settings = app.state.settings
        app.state.role_agents = build_role_agents(
            app.state.agent_catalog,
            app.state.llm_resolver,
            web_search=app.state.web_search,
            research_max_queries=settings.research_max_queries,
        )

    return reload


def get_team_roster(request: Request) -> TeamRoster:
    app = request.app
    return YamlTeamRoster(
        app.state.agent_catalog, app.state.team_overrides, _rebuild_role_agents(app)
    )


def get_list_team(
    roster: Annotated[TeamRoster, Depends(get_team_roster)],
) -> ListTeam:
    return ListTeam(roster)


def get_reassign_team_member(
    roster: Annotated[TeamRoster, Depends(get_team_roster)],
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
    audit: Annotated[GovernanceAuditLog, Depends(get_governance_audit_log)],
) -> ReassignTeamMember:
    return ReassignTeamMember(roster, registry, vault, audit, lambda: datetime.now(UTC))


def get_provider_model_catalog(request: Request) -> ProviderModelCatalog:
    return request.app.state.provider_model_catalog  # type: ignore[no-any-return]


def get_list_provider_models(
    catalog: Annotated[ProviderModelCatalog, Depends(get_provider_model_catalog)],
    registry: Annotated[AIProviderRegistry, Depends(get_ai_provider_registry)],
    vault: Annotated[CredentialVault, Depends(get_credential_vault)],
) -> ListProviderModels:
    return ListProviderModels(catalog, registry, vault)
