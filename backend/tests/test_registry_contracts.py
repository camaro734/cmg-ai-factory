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
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId, WorkspaceRecord
from app.domain.ports.agent_run_registry import AgentRunAlreadyExistsError
from app.domain.ports.ai_provider_audit_log import (
    AIProviderAuditAction,
    AIProviderAuditEntry,
)
from app.domain.ports.execution_registry import ExecutionAlreadyExistsError
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from app.infrastructure.state.json_ai_provider_audit_log import JsonAIProviderAuditLog
from app.infrastructure.state.json_ai_provider_registry import JsonAIProviderRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry
from app.infrastructure.state.postgres_agent_run_registry import PostgresAgentRunRegistry
from app.infrastructure.state.postgres_ai_provider_audit_log import PostgresAIProviderAuditLog
from app.infrastructure.state.postgres_ai_provider_registry import PostgresAIProviderRegistry
from app.infrastructure.state.postgres_execution_registry import PostgresExecutionRegistry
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
