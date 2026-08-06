"""Lanzamiento del developer (Claude Code) por cuenta del pipeline.

Fase 4 del troceo de `RunPipeline`: este colaborador concentra todo lo que hace
falta para lanzar UNA ronda del developer y dejar su rastro — el ejecutor del
agente, el inspector de cambios del workspace, el registro de `AgentRunRecord`,
y el binario, el plazo y el presupuesto por ronda —, tanto en la ronda inicial
como en cada corrección del bucle (ADR 0015), que deriva su invocación con el
prompt de corrección y un `run_request_id` propio.

A diferencia de las fases 1-3, aquí sí hay un efecto: persistir el
`AgentRunRecord` (nace `running`, termina con su estado, salida redactada y
cambios). Es deliberado — ese registro ES el rastro del developer, no estado
del pipeline —; lo que sigue siendo del pipeline es todo lo demás: fases,
rondas, presupuesto acumulado, detenciones y transiciones.

Mismo desenlace y misma redacción que `RunClaudeAgent._execute_and_record`,
pero orquestado por el pipeline, que ya sostiene los bloqueos (ADR 0014).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from app.core.logging import get_logger
from app.domain.entities.agent_run import AgentRunRecord, AgentRunStatus
from app.domain.entities.execution import ExecutionRecord
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.workspace import WorkspaceRecord, WorktreeEntry
from app.domain.ports.agent_executor import AgentExecutor, AgentInvocation
from app.domain.ports.agent_run_registry import AgentRunAlreadyExistsError, AgentRunRegistry
from app.domain.ports.workspace_change_inspector import WorkspaceChangeInspector
from app.domain.services import agent_run_rules, agent_target, command_target, output_safety

logger = get_logger(__name__)


class DeveloperRunner:
    def __init__(
        self,
        executor: AgentExecutor,
        change_inspector: WorkspaceChangeInspector,
        agent_runs: AgentRunRegistry,
        *,
        binary_path: str,
        timeout_seconds: int,
        max_budget_usd: float,
    ) -> None:
        self._executor = executor
        self._change_inspector = change_inspector
        self._agent_runs = agent_runs
        self._binary_path = binary_path
        self._timeout_seconds = timeout_seconds
        self._max_budget_usd = max_budget_usd

    @property
    def max_budget_usd(self) -> float:
        """El tope por ronda: es lo que el pipeline acumula como coste (ADR 0015)."""
        return self._max_budget_usd

    def build_invocation(
        self,
        *,
        model: str,
        prompt: str,
        workspace: WorkspaceRecord,
        project: ProjectMetadata,
        worktree: WorktreeEntry,
        execution_branch: str,
    ) -> AgentInvocation:
        """La invocación de la ronda inicial, con el binario, plazo y presupuesto
        de esta instancia. Las correcciones derivan de ella con `replace`.

        Deja pasar `command_target.CommandTargetError`: quien llama decide cómo
        traducirla (el pipeline la convierte en un 409 al preparar).
        """
        return agent_target.build_agent_invocation(
            binary_path=self._binary_path,
            model=model,
            prompt=prompt,
            timeout_seconds=self._timeout_seconds,
            max_budget_usd=self._max_budget_usd,
            workspace_path=workspace.path,
            project_local_path=project.local_path,
            project_workspace_path=project.workspace_path,
            worktree=worktree,
            execution_branch=execution_branch,
            default_branch=project.default_branch,
        )

    def run(
        self,
        *,
        execution: ExecutionRecord,
        workspace: WorkspaceRecord,
        project: ProjectMetadata,
        model: str,
        requested_by: str,
        invocation: AgentInvocation,
        run_request_id: str,
    ) -> AgentRunRecord:
        """Lanza el developer y persiste su `AgentRunRecord` de principio a fin."""
        run_id = agent_run_rules.build_agent_run_id(run_request_id)
        inicio = datetime.now(UTC)

        inicial = AgentRunRecord(
            agent_run_id=run_id,
            agent_run_request_id=run_request_id,
            execution_id=execution.execution_id.value,
            workspace_id=workspace.workspace_id,
            project_key=project.key,
            model=model,
            status=AgentRunStatus.RUNNING,
            timeout_seconds=invocation.timeout_seconds,
            started_at=inicio,
            requested_by=requested_by,
            prompt_digest=agent_run_rules.prompt_digest(invocation.prompt),
            plan_fingerprint=execution.plan_fingerprint,
            prompt_chars=len(invocation.prompt),
        )
        try:
            self._agent_runs.save_new(inicial)
        except AgentRunAlreadyExistsError:
            # El pipeline es único por ejecución (lo garantiza save_new del
            # pipeline), así que esto no debería ocurrir; si ocurre, se reutiliza.
            self._agent_runs.update(inicial)

        resultado = self._executor.run(invocation)
        cambios = self._change_inspector.changes_in(workspace.path)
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
                    workspace_path=workspace.path,
                    project_local_path=project.local_path,
                    project_workspace_path=project.workspace_path,
                ),
            ),
            changes=cambios,
            warnings=agent_run_rules.warnings_for(estado, cambios),
        )
        self._agent_runs.update(terminado)
        logger.info(
            "pipeline_developer_terminado",
            execution_id=execution.execution_id.value,
            status=estado.value,
        )
        return terminado
