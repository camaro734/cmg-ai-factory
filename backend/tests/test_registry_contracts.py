"""Contrato común de los registros: JSON y Postgres deben cumplirlo igual.

ADR 0012. Cada test se ejecuta **dos veces**, una por cada backend, gracias a
fixtures parametrizadas. Así se garantiza que el adaptador Postgres respeta el
mismo contrato de puerto que el JSON: mismo comportamiento de `save_new`
exclusivo, `update` atómico, `get`/`list_all` y `delete`.

Lo que aquí NO se prueba —permisos de fichero, marca `managed_by`, ausencia de
temporales— es específico del adaptador JSON y vive en `test_workspace_registry.py`:
son detalles del medio, no del contrato del puerto. La frontera de "lo nuestro"
en Postgres es la propia tabla, no una marca dentro del registro.

Los tests de Postgres se saltan si Docker no está disponible (ver `conftest_db.py`).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.entities.agent_run import (
    AgentRunId,
    AgentRunRecord,
    AgentRunStatus,
    WorkspaceChanges,
)
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.ai_provider import (
    AIProviderId,
    AIProviderSettings,
    ProviderConnectionTestResult,
)
from app.domain.entities.command_run import CommandOutput
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.pipeline import (
    DesignPhase,
    DesignRound,
    DesignStatus,
    PipelinePhaseName,
    PipelinePhaseResult,
    PipelinePhaseStatus,
    PipelineRun,
    PipelineStatus,
    RepairRound,
    ReportArtifact,
    SecurityFindingRecord,
    SecurityOutcome,
    VerificationRecord,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId, WorkspaceRecord
from app.domain.ports.agent_run_registry import AgentRunAlreadyExistsError
from app.domain.ports.ai_provider_audit_log import (
    AIProviderAuditAction,
    AIProviderAuditEntry,
)
from app.domain.ports.execution_registry import ExecutionAlreadyExistsError
from app.domain.ports.git_provider import PullRequest
from app.domain.ports.pipeline_registry import PipelineAlreadyExistsError
from app.domain.services import pipeline_rules
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from app.infrastructure.state.json_ai_provider_audit_log import JsonAIProviderAuditLog
from app.infrastructure.state.json_ai_provider_registry import JsonAIProviderRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_pipeline_registry import JsonPipelineRegistry
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry
from app.infrastructure.state.postgres_agent_run_registry import PostgresAgentRunRegistry
from app.infrastructure.state.postgres_ai_provider_audit_log import PostgresAIProviderAuditLog
from app.infrastructure.state.postgres_ai_provider_registry import PostgresAIProviderRegistry
from app.infrastructure.state.postgres_execution_registry import PostgresExecutionRegistry
from app.infrastructure.state.postgres_pipeline_registry import PostgresPipelineRegistry
from app.infrastructure.state.postgres_workspace_registry import PostgresWorkspaceRegistry

# Reexporta las fixtures de Postgres (contenedor efímero).
from tests.conftest_db import postgres_engine, postgres_session_factory  # noqa: F401

BACKENDS = ["json", "postgres"]

FIXED = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)


def _pg_factory(request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    """Obtiene la fábrica de sesiones solo para el backend Postgres.

    Se pide de forma perezosa: en el caso `json` no se toca `postgres_*`, así que
    los tests del backend JSON nunca requieren Docker.
    """
    return request.getfixturevalue("postgres_session_factory")


# --- Ejecuciones ------------------------------------------------------------


def _execution(status: ExecutionStatus = ExecutionStatus.READY) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=ExecutionId("exec--tarea-x--0123456789ab"),
        work_request_id="wr-1",
        project_key=ProjectKey.ERP,
        agent=AgentRole.DEVELOPER,
        risk=RiskLevel.LOW,
        requires_human_approval=False,
        steps=(
            ExecutionStep(order=1, kind=PlanStepKind.IMPLEMENT_CHANGE),
            ExecutionStep(order=2, kind=PlanStepKind.RUN_VERIFICATIONS),
        ),
        step_count=2,
        plan_fingerprint="fp-abc",
        description_digest="dig-abc",
        branch=AiBranch("ai/task/x"),
        status=status,
        created_at=FIXED,
        created_by="test-admin",
        updated_at=FIXED,
        # Tarea visual (ADR 0019): cubre el round-trip de la columna/campo nuevo.
        visual=True,
    )


@pytest.fixture(params=BACKENDS)
def execution_registry(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonExecutionRegistry(tmp_path / "executions")
    return PostgresExecutionRegistry(_pg_factory(request))


def test_execution_save_and_get_roundtrip(execution_registry) -> None:  # type: ignore[no-untyped-def]
    record = _execution()
    execution_registry.save_new(record)
    assert execution_registry.get(record.execution_id) == record


def test_execution_get_missing_is_none(execution_registry) -> None:  # type: ignore[no-untyped-def]
    assert execution_registry.get(ExecutionId("exec--nada--000000000000")) is None


def test_execution_list_empty(execution_registry) -> None:  # type: ignore[no-untyped-def]
    assert execution_registry.list_all() == ()


def test_execution_list_after_save(execution_registry) -> None:  # type: ignore[no-untyped-def]
    execution_registry.save_new(_execution())
    assert len(execution_registry.list_all()) == 1


def test_execution_save_new_is_exclusive(execution_registry) -> None:  # type: ignore[no-untyped-def]
    record = _execution()
    execution_registry.save_new(record)
    with pytest.raises(ExecutionAlreadyExistsError):
        execution_registry.save_new(record)


def test_execution_update_replaces(execution_registry) -> None:  # type: ignore[no-untyped-def]
    record = _execution()
    execution_registry.save_new(record)
    # Una ejecución PREPARED debe registrar su workspace (invariante del dominio):
    # ambos campos se fijan a la vez para no violarla al construir el registro.
    prepared = replace(
        record,
        status=ExecutionStatus.PREPARED,
        workspace_id=WorkspaceId("erp--x--0123456789ab"),
    )
    execution_registry.update(prepared)
    fetched = execution_registry.get(record.execution_id)
    assert fetched is not None
    assert fetched.status is ExecutionStatus.PREPARED


# --- Ejecuciones de agente --------------------------------------------------


def _agent_run(status: AgentRunStatus = AgentRunStatus.RUNNING) -> AgentRunRecord:
    if status is AgentRunStatus.RUNNING:
        return AgentRunRecord(
            agent_run_id=AgentRunId("arun--claude--0123456789ab"),
            agent_run_request_id="arr-1",
            execution_id="exec--tarea-x--0123456789ab",
            workspace_id=WorkspaceId("erp--x--0123456789ab"),
            project_key=ProjectKey.ERP,
            model="claude-sonnet-4-6",
            status=AgentRunStatus.RUNNING,
            timeout_seconds=900,
            started_at=FIXED,
            requested_by="test-admin",
            prompt_digest="pd-abc",
            plan_fingerprint="fp-abc",
            prompt_chars=1200,
        )
    return AgentRunRecord(
        agent_run_id=AgentRunId("arun--claude--0123456789ab"),
        agent_run_request_id="arr-1",
        execution_id="exec--tarea-x--0123456789ab",
        workspace_id=WorkspaceId("erp--x--0123456789ab"),
        project_key=ProjectKey.ERP,
        model="claude-sonnet-4-6",
        status=AgentRunStatus.SUCCEEDED,
        timeout_seconds=900,
        started_at=FIXED,
        requested_by="test-admin",
        prompt_digest="pd-abc",
        plan_fingerprint="fp-abc",
        prompt_chars=1200,
        finished_at=FIXED,
        exit_code=0,
        duration_ms=4200,
        output=CommandOutput(stdout="ok", stderr=""),
        changes=WorkspaceChanges(files_modified=2, lines_added=10, paths=("a.py", "b.py")),
    )


@pytest.fixture(params=BACKENDS)
def agent_run_registry(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonAgentRunRegistry(tmp_path / "agent_runs")
    return PostgresAgentRunRegistry(_pg_factory(request))


def test_agent_run_save_and_get_roundtrip(agent_run_registry) -> None:  # type: ignore[no-untyped-def]
    record = _agent_run()
    agent_run_registry.save_new(record)
    assert agent_run_registry.get(record.agent_run_id) == record


def test_agent_run_terminal_roundtrip(agent_run_registry) -> None:  # type: ignore[no-untyped-def]
    record = _agent_run(status=AgentRunStatus.SUCCEEDED)
    agent_run_registry.save_new(record)
    assert agent_run_registry.get(record.agent_run_id) == record


def test_agent_run_get_missing_is_none(agent_run_registry) -> None:  # type: ignore[no-untyped-def]
    assert agent_run_registry.get(AgentRunId("arun--claude--ffffffffffff")) is None


def test_agent_run_save_new_is_exclusive(agent_run_registry) -> None:  # type: ignore[no-untyped-def]
    record = _agent_run()
    agent_run_registry.save_new(record)
    with pytest.raises(AgentRunAlreadyExistsError):
        agent_run_registry.save_new(record)


def test_agent_run_update_replaces(agent_run_registry) -> None:  # type: ignore[no-untyped-def]
    agent_run_registry.save_new(_agent_run())
    agent_run_registry.update(_agent_run(status=AgentRunStatus.SUCCEEDED))
    fetched = agent_run_registry.get(AgentRunId("arun--claude--0123456789ab"))
    assert fetched is not None
    assert fetched.status is AgentRunStatus.SUCCEEDED
    assert fetched.changes is not None


# --- Pipelines --------------------------------------------------------------


def _pipeline(status: PipelineStatus = PipelineStatus.RUNNING) -> PipelineRun:
    phases = pipeline_rules.initial_phases()
    if status is PipelineStatus.RUNNING:
        return PipelineRun(
            execution_id="exec--tarea-x--0123456789ab",
            project_key=ProjectKey.ERP,
            branch="ai/task/x",
            status=PipelineStatus.RUNNING,
            phases=phases,
            started_at=FIXED,
            updated_at=FIXED,
            requested_by="test-admin",
        )
    # Un pipeline terminado con toda la salida tipada, para probar el round-trip
    # completo de las columnas JSONB / del JSON.
    for nombre in PipelinePhaseName:
        phases = pipeline_rules.with_phase(
            phases, nombre, PipelinePhaseStatus.SUCCEEDED, finished_at=FIXED
        )
    return PipelineRun(
        execution_id="exec--tarea-x--0123456789ab",
        project_key=ProjectKey.ERP,
        branch="ai/task/x",
        status=PipelineStatus.AWAITING_APPROVAL,
        phases=phases,
        started_at=FIXED,
        updated_at=FIXED,
        finished_at=FIXED,
        requested_by="test-admin",
        developer_agent_run_id="arun--claude--0123456789ab",
        security=SecurityOutcome(
            decision="approve",
            findings=(SecurityFindingRecord(kind="exposed_secret", detail="aviso"),),
        ),
        verifications=(
            VerificationRecord(name="lint", status="succeeded", exit_code=0),
            VerificationRecord(name="typecheck", status="succeeded", exit_code=0),
        ),
        changes=WorkspaceChanges(files_created=1, lines_added=3, paths=("nuevo.py",)),
        report=ReportArtifact(path="exec--tarea-x--0123456789ab.md", markdown="# Informe"),
        pull_request=PullRequest(
            number=7, url="https://example.invalid/pr/7", title="[AI] x", branch="ai/task/x"
        ),
        warnings=("un aviso",),
        # Una ronda de corrección con su salida tipada, para probar el round-trip
        # de las columnas/campos nuevos del ADR 0015 en ambos backends.
        repairs=(
            RepairRound(
                attempt=1,
                phases=_repair_phases_all_succeeded(),
                developer_agent_run_id="arun--claude--fedcba987654",
                security=SecurityOutcome(decision="approve"),
                verifications=(
                    VerificationRecord(name="typecheck", status="succeeded", exit_code=0),
                ),
                changes=WorkspaceChanges(files_modified=1, lines_added=1, paths=("nuevo.py",)),
            ),
        ),
        resolved_attempt=1,
        budget_usd=10.0,
        # Fase de diseño aprobada (ADR 0019): cubre el round-trip de la columna
        # `design` / del campo JSON en ambos backends.
        design=DesignPhase(
            status=DesignStatus.APPROVED,
            rounds=(
                DesignRound(
                    round=1,
                    mockup_html="<!doctype html><html><body><h1>Mockup</h1></body></html>",
                    notes="Nota de diseño.",
                    feedback=None,
                    created_at=FIXED,
                ),
                DesignRound(
                    round=2,
                    mockup_html="<!doctype html><html><body><h1>Mockup v2</h1></body></html>",
                    notes="Nota de diseño v2.",
                    feedback="Haz el título más grande",
                    created_at=FIXED,
                ),
            ),
            approved_round=2,
            started_at=FIXED,
            finished_at=FIXED,
        ),
    )


def _repair_phases_all_succeeded() -> tuple[PipelinePhaseResult, ...]:
    phases = pipeline_rules.initial_repair_phases()
    for fase in phases:
        phases = pipeline_rules.with_phase(
            phases, fase.name, PipelinePhaseStatus.SUCCEEDED, finished_at=FIXED
        )
    return phases


@pytest.fixture(params=BACKENDS)
def pipeline_registry(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonPipelineRegistry(tmp_path / "pipelines")
    return PostgresPipelineRegistry(_pg_factory(request))


def test_pipeline_save_and_get_roundtrip(pipeline_registry) -> None:  # type: ignore[no-untyped-def]
    record = _pipeline()
    pipeline_registry.save_new(record)
    assert pipeline_registry.get(record.execution_id) == record


def test_pipeline_terminal_roundtrip(pipeline_registry) -> None:  # type: ignore[no-untyped-def]
    record = _pipeline(status=PipelineStatus.AWAITING_APPROVAL)
    pipeline_registry.save_new(record)
    assert pipeline_registry.get(record.execution_id) == record


def test_pipeline_get_missing_is_none(pipeline_registry) -> None:  # type: ignore[no-untyped-def]
    assert pipeline_registry.get("exec--nada--000000000000") is None


def test_pipeline_save_new_is_exclusive(pipeline_registry) -> None:  # type: ignore[no-untyped-def]
    record = _pipeline()
    pipeline_registry.save_new(record)
    with pytest.raises(PipelineAlreadyExistsError):
        pipeline_registry.save_new(record)


def test_pipeline_update_replaces(pipeline_registry) -> None:  # type: ignore[no-untyped-def]
    pipeline_registry.save_new(_pipeline())
    pipeline_registry.update(_pipeline(status=PipelineStatus.AWAITING_APPROVAL))
    fetched = pipeline_registry.get("exec--tarea-x--0123456789ab")
    assert fetched is not None
    assert fetched.status is PipelineStatus.AWAITING_APPROVAL
    assert fetched.pull_request is not None


def test_pipeline_list_after_save(pipeline_registry) -> None:  # type: ignore[no-untyped-def]
    pipeline_registry.save_new(_pipeline())
    assert len(pipeline_registry.list_all()) == 1


# --- Workspaces -------------------------------------------------------------


def _workspace() -> WorkspaceRecord:
    return WorkspaceRecord(
        workspace_id=WorkspaceId("erp--feat-algo--0123456789ab"),
        project_key=ProjectKey.ERP,
        branch=AiBranch("ai/feat/algo"),
        base_branch="main",
        path=Path("/opt/cmg-ai-factory/workspaces/erp/feat-algo"),
        created_at=FIXED,
        created_by="test-admin",
    )


@pytest.fixture(params=BACKENDS)
def workspace_registry_impl(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonWorkspaceRegistry(tmp_path / "workspaces")
    return PostgresWorkspaceRegistry(_pg_factory(request))


def test_workspace_save_and_get_roundtrip(workspace_registry_impl) -> None:  # type: ignore[no-untyped-def]
    record = _workspace()
    workspace_registry_impl.save(record)
    assert workspace_registry_impl.get(record.workspace_id) == record


def test_workspace_save_overwrites(workspace_registry_impl) -> None:  # type: ignore[no-untyped-def]
    workspace_registry_impl.save(_workspace())
    workspace_registry_impl.save(_workspace())  # mismo id, no debe fallar ni duplicar
    assert len(workspace_registry_impl.list_all()) == 1


def test_workspace_delete(workspace_registry_impl) -> None:  # type: ignore[no-untyped-def]
    record = _workspace()
    workspace_registry_impl.save(record)
    workspace_registry_impl.delete(record.workspace_id)
    assert workspace_registry_impl.get(record.workspace_id) is None
    assert workspace_registry_impl.list_all() == ()


def test_workspace_delete_missing_does_not_fail(workspace_registry_impl) -> None:  # type: ignore[no-untyped-def]
    workspace_registry_impl.delete(WorkspaceId("erp--nada--000000000000"))


def test_workspace_list_empty(workspace_registry_impl) -> None:  # type: ignore[no-untyped-def]
    assert workspace_registry_impl.list_all() == ()


# --- Proveedores de IA (configuración) --------------------------------------


def _provider(enabled: bool = False) -> AIProviderSettings:
    return AIProviderSettings(
        provider_id=AIProviderId.OPENAI,
        enabled=enabled,
        display_name="OpenAI",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        default_voice_id=None,
        default_voice_model=None,
        timeout_seconds=30,
        max_retries=2,
        has_credential=False,
        credential_updated_at=None,
        last_test=ProviderConnectionTestResult(
            tested_at=FIXED,
            tested_by="test-admin",
            success=True,
            detail="ok",
        ),
        updated_at=FIXED,
        updated_by="test-admin",
    )


@pytest.fixture(params=BACKENDS)
def ai_provider_registry(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonAIProviderRegistry(tmp_path / "ai_providers")
    return PostgresAIProviderRegistry(_pg_factory(request))


def test_provider_save_and_get_roundtrip(ai_provider_registry) -> None:  # type: ignore[no-untyped-def]
    record = _provider()
    ai_provider_registry.save(record)
    assert ai_provider_registry.get(record.provider_id) == record


def test_provider_credential_state_not_persisted(ai_provider_registry) -> None:  # type: ignore[no-untyped-def]
    """`has_credential`/`credential_updated_at` los aporta el cofre, no el registro."""
    ai_provider_registry.save(_provider())
    fetched = ai_provider_registry.get(AIProviderId.OPENAI)
    assert fetched is not None
    assert fetched.has_credential is False
    assert fetched.credential_updated_at is None


def test_provider_save_overwrites(ai_provider_registry) -> None:  # type: ignore[no-untyped-def]
    ai_provider_registry.save(_provider(enabled=False))
    ai_provider_registry.save(_provider(enabled=True))
    fetched = ai_provider_registry.get(AIProviderId.OPENAI)
    assert fetched is not None
    assert fetched.enabled is True
    assert len(ai_provider_registry.list_all()) == 1


def test_provider_list_empty(ai_provider_registry) -> None:  # type: ignore[no-untyped-def]
    assert ai_provider_registry.list_all() == ()


# --- Auditoría de proveedores -----------------------------------------------


def _audit_entry(
    action: AIProviderAuditAction, occurred_at: datetime, outcome: str = "success"
) -> AIProviderAuditEntry:
    return AIProviderAuditEntry(
        occurred_at=occurred_at,
        actor="test-admin",
        provider_id=AIProviderId.OPENAI,
        action=action,
        outcome=outcome,
    )


@pytest.fixture(params=BACKENDS)
def ai_provider_audit_log(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonAIProviderAuditLog(tmp_path / "ai_provider_audit")
    return PostgresAIProviderAuditLog(_pg_factory(request))


def test_audit_record_and_list(ai_provider_audit_log) -> None:  # type: ignore[no-untyped-def]
    entry = _audit_entry(AIProviderAuditAction.SETTINGS_UPDATED, FIXED)
    ai_provider_audit_log.record(entry)
    assert ai_provider_audit_log.list_all() == (entry,)


def test_audit_list_empty(ai_provider_audit_log) -> None:  # type: ignore[no-untyped-def]
    assert ai_provider_audit_log.list_all() == ()


def test_audit_ordered_by_occurred_at(ai_provider_audit_log) -> None:  # type: ignore[no-untyped-def]
    later = datetime(2026, 7, 20, 13, 0, tzinfo=UTC)
    ai_provider_audit_log.record(_audit_entry(AIProviderAuditAction.CONNECTION_TESTED, later))
    ai_provider_audit_log.record(_audit_entry(AIProviderAuditAction.SETTINGS_UPDATED, FIXED))
    entries = ai_provider_audit_log.list_all()
    assert [e.occurred_at for e in entries] == [FIXED, later]


def test_audit_filter_by_provider(ai_provider_audit_log) -> None:  # type: ignore[no-untyped-def]
    ai_provider_audit_log.record(_audit_entry(AIProviderAuditAction.SETTINGS_UPDATED, FIXED))
    same = ai_provider_audit_log.list_all(AIProviderId.OPENAI)
    other = ai_provider_audit_log.list_all(AIProviderId.ANTHROPIC)
    assert len(same) == 1
    assert other == ()


# --- Auditoría de gobernanza (ADR 0016) -------------------------------------

from app.domain.ports.governance_audit_log import (  # noqa: E402
    GovernanceAction,
    GovernanceAuditEntry,
)
from app.infrastructure.state.json_governance_audit_log import (  # noqa: E402
    JsonGovernanceAuditLog,
)
from app.infrastructure.state.postgres_governance_audit_log import (  # noqa: E402
    PostgresGovernanceAuditLog,
)


def _governance_entry(action: GovernanceAction, occurred_at: datetime) -> GovernanceAuditEntry:
    return GovernanceAuditEntry(
        occurred_at=occurred_at,
        actor="admin",
        action=action,
        description_digest="d" * 64,
        classification_rule="Tema sensible",
        block_category="frontier",
        options_offered=("unblock_as_is", "keep_blocked"),
        chosen_option="unblock_as_is",
        outcome="executed",
    )


@pytest.fixture(params=BACKENDS)
def governance_audit_log(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonGovernanceAuditLog(tmp_path / "governance_audit")
    return PostgresGovernanceAuditLog(_pg_factory(request))


def test_governance_record_and_list(governance_audit_log) -> None:  # type: ignore[no-untyped-def]
    entry = _governance_entry(GovernanceAction.UNBLOCKED, FIXED)
    governance_audit_log.record(entry)
    assert governance_audit_log.list_all() == (entry,)


def test_governance_list_empty(governance_audit_log) -> None:  # type: ignore[no-untyped-def]
    assert governance_audit_log.list_all() == ()


def test_governance_ordered_by_occurred_at(governance_audit_log) -> None:  # type: ignore[no-untyped-def]
    later = datetime(2026, 7, 20, 13, 0, tzinfo=UTC)
    governance_audit_log.record(_governance_entry(GovernanceAction.RESOLUTION_OFFERED, later))
    governance_audit_log.record(_governance_entry(GovernanceAction.UNBLOCKED, FIXED))
    assert [e.occurred_at for e in governance_audit_log.list_all()] == [FIXED, later]


# --- Despliegues (ADR 0017) -------------------------------------------------

from app.domain.entities.deploy import (  # noqa: E402
    DeployRun,
    DeployStatus,
    DeployTriggerKind,
)
from app.domain.services import deploy_rules  # noqa: E402
from app.infrastructure.state.json_deploy_registry import JsonDeployRegistry  # noqa: E402
from app.infrastructure.state.postgres_deploy_registry import (  # noqa: E402
    PostgresDeployRegistry,
)


def _deploy(status: DeployStatus = DeployStatus.RUNNING) -> DeployRun:
    if status is DeployStatus.RUNNING:
        return DeployRun(
            deploy_id="deploy--abc123",
            status=DeployStatus.RUNNING,
            trigger=DeployTriggerKind.MANUAL,
            triggered_by="admin",
            phases=deploy_rules.initial_phases(),
            started_at=FIXED,
            updated_at=FIXED,
        )
    from app.domain.entities.deploy import DeployPhaseStatus

    phases = deploy_rules.initial_phases()
    for fase in list(phases):
        phases = deploy_rules.with_phase(
            phases, fase.name, DeployPhaseStatus.SUCCEEDED, finished_at=FIXED
        )
    return DeployRun(
        deploy_id="deploy--abc123",
        status=DeployStatus.SUCCEEDED,
        trigger=DeployTriggerKind.APPROVAL,
        triggered_by="admin",
        execution_id="exec--x--0123456789ab",
        from_commit="sha-old",
        to_commit="sha-new",
        phases=phases,
        started_at=FIXED,
        updated_at=FIXED,
        finished_at=FIXED,
        log=("Actualizado a sha-new.",),
    )


@pytest.fixture(params=BACKENDS)
def deploy_registry(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "json":
        return JsonDeployRegistry(tmp_path / "deploys")
    return PostgresDeployRegistry(_pg_factory(request))


def test_deploy_save_and_get_roundtrip(deploy_registry) -> None:  # type: ignore[no-untyped-def]
    record = _deploy(DeployStatus.SUCCEEDED)
    deploy_registry.save_new(record)
    assert deploy_registry.get(record.deploy_id) == record


def test_deploy_save_new_is_exclusive(deploy_registry) -> None:  # type: ignore[no-untyped-def]
    from app.domain.ports.deploy_registry import DeployAlreadyExistsError

    record = _deploy()
    deploy_registry.save_new(record)
    with pytest.raises(DeployAlreadyExistsError):
        deploy_registry.save_new(record)


def test_deploy_update_replaces(deploy_registry) -> None:  # type: ignore[no-untyped-def]
    deploy_registry.save_new(_deploy())
    deploy_registry.update(_deploy(DeployStatus.SUCCEEDED))
    fetched = deploy_registry.get("deploy--abc123")
    assert fetched is not None and fetched.status is DeployStatus.SUCCEEDED
