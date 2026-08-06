"""Aprobación de un clic y disparo del despliegue (ADR 0017).

El proveedor de Git (merge/close), el disparador del despliegue y el catálogo se
sustituyen por dobles; los registros son reales (JSON en `tmp_path`). Se comprueba
la lógica: aprobar la fábrica fusiona y encadena el despliegue; aprobar otro
proyecto fusiona y queda en `merged`; rechazar cierra el PR con motivo; y todo
queda auditado.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.use_cases.deploy_commands import (
    ApproveDelivery,
    DeliveryOutcome,
    RejectDelivery,
    StartDeploy,
)
from app.core.exceptions import ConflictError
from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.deploy import DeployTriggerKind
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.pipeline import PipelineRun, PipelineStatus
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import PreferredAgent, ProjectMetadata
from app.domain.entities.workspace import WorkspaceId
from app.domain.ports.deploy_ports import DeployTrigger
from app.domain.ports.git_provider import GitProvider, PullRequest, RemoteRepository
from app.domain.ports.governance_audit_log import GovernanceAction
from app.domain.ports.project_catalog import ProjectCatalog
from app.infrastructure.state.json_deploy_registry import JsonDeployRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_governance_audit_log import JsonGovernanceAuditLog
from app.infrastructure.state.json_pipeline_registry import JsonPipelineRegistry
from tests.conftest import REPOSITORIO_DE_PRUEBA

FIXED = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)
EXEC_ID = "exec--entrega--0123456789ab"


class ProveedorFalso(GitProvider):
    name = "falso"

    def __init__(self) -> None:
        self.fusionados: list[int] = []
        self.cerrados: list[tuple[int, str]] = []

    async def create_repository(
        self, owner: str, name: str, *, private: bool, description: str
    ) -> RemoteRepository:
        raise NotImplementedError

    async def create_branch(self, repository: str, branch: str, base: str) -> None:  # noqa: D102
        pass

    async def open_pull_request(self, repository: str, **kwargs: object) -> PullRequest:  # type: ignore[override]
        raise NotImplementedError

    async def merge_pull_request(self, repository: str, *, number: int, method: str) -> None:
        self.fusionados.append(number)

    async def close_pull_request(self, repository: str, *, number: int, comment: str) -> None:
        self.cerrados.append((number, comment))


class DisparadorFalso(DeployTrigger):
    def __init__(self) -> None:
        self.disparos: list[str] = []

    def trigger(self, deploy_id: str) -> None:
        self.disparos.append(deploy_id)


class CatalogoDe(ProjectCatalog):
    def __init__(self, project: ProjectMetadata) -> None:
        self._project = project

    def get(self, key: ProjectKey) -> ProjectMetadata | None:
        return self._project if key is self._project.key else None

    def list_all(self) -> tuple[ProjectMetadata, ...]:
        return (self._project,)


def _project(key: ProjectKey, tmp_path: Path) -> ProjectMetadata:
    return ProjectMetadata(
        key=key,
        name="Proyecto",
        local_path=tmp_path / "repo",
        workspace_path=tmp_path / "ws",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        preferred_agents=(
            PreferredAgent(role=AgentRole.DEVELOPER, provider="anthropic", model="claude-sonnet-5"),
        ),
    )


def _execution(
    project: ProjectKey, status: ExecutionStatus = ExecutionStatus.AWAITING_APPROVAL
) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=ExecutionId(EXEC_ID),
        work_request_id="wr-1",
        project_key=project,
        agent=AgentRole.DEVELOPER,
        risk=RiskLevel.LOW,
        requires_human_approval=False,
        steps=(ExecutionStep(order=1, kind=PlanStepKind.IMPLEMENT_CHANGE),),
        step_count=1,
        plan_fingerprint="fp",
        description_digest="dig",
        branch=AiBranch("ai/task/x"),
        status=status,
        created_at=FIXED,
        created_by="admin",
        updated_at=FIXED,
        workspace_id=WorkspaceId("factory--x--0123456789ab"),
    )


def _pipeline_con_pr() -> PipelineRun:
    from app.domain.entities.pipeline import PipelinePhaseStatus
    from app.domain.services import pipeline_rules

    fases = pipeline_rules.initial_phases()
    for fase in list(fases):
        fases = pipeline_rules.with_phase(
            fases, fase.name, PipelinePhaseStatus.SUCCEEDED, finished_at=FIXED
        )
    return PipelineRun(
        execution_id=EXEC_ID,
        project_key=ProjectKey.FACTORY,
        branch="ai/task/x",
        status=PipelineStatus.AWAITING_APPROVAL,
        phases=fases,
        started_at=FIXED,
        updated_at=FIXED,
        finished_at=FIXED,
        requested_by="admin",
        pull_request=PullRequest(number=7, url="https://x/pull/7", title="t", branch="ai/task/x"),
    )


@pytest.fixture
def entorno(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    executions = JsonExecutionRegistry(tmp_path / "executions")
    pipelines = JsonPipelineRegistry(tmp_path / "pipelines")
    deploys = JsonDeployRegistry(tmp_path / "deploys")
    audit = JsonGovernanceAuditLog(tmp_path / "gov")
    pipelines.save_new(_pipeline_con_pr())
    return {
        "executions": executions,
        "pipelines": pipelines,
        "deploys": deploys,
        "audit": audit,
        "tmp_path": tmp_path,
    }


def _approve(entorno: dict[str, object], project: ProjectKey) -> ApproveDelivery:
    provider = ProveedorFalso()
    trigger = DisparadorFalso()
    entorno["provider"] = provider
    entorno["trigger"] = trigger
    return ApproveDelivery(
        entorno["executions"],  # type: ignore[arg-type]
        entorno["pipelines"],  # type: ignore[arg-type]
        CatalogoDe(_project(project, entorno["tmp_path"])),  # type: ignore[arg-type]
        provider,
        entorno["audit"],  # type: ignore[arg-type]
        entorno["deploys"],  # type: ignore[arg-type]
        trigger,
        lambda: FIXED,
        merge_method="merge",
    )


async def test_aprobar_la_fabrica_fusiona_y_encadena_el_despliegue(
    entorno: dict[str, object],
) -> None:
    entorno["executions"].save_new(_execution(ProjectKey.FACTORY))  # type: ignore[attr-defined]
    use_case = _approve(entorno, ProjectKey.FACTORY)

    decision = await use_case.execute(EXEC_ID, approved_by="admin")

    assert decision.outcome is DeliveryOutcome.DEPLOYING
    assert decision.deploy_id is not None
    assert entorno["provider"].fusionados == [7]  # type: ignore[attr-defined]
    assert entorno["trigger"].disparos == [decision.deploy_id]  # type: ignore[attr-defined]
    ejecucion = entorno["executions"].get(ExecutionId(EXEC_ID))  # type: ignore[attr-defined]
    assert ejecucion.status is ExecutionStatus.DEPLOYING
    # El despliegue nació disparado, y todo quedó auditado.
    deploy = entorno["deploys"].get(decision.deploy_id)  # type: ignore[attr-defined]
    assert deploy is not None and deploy.trigger is DeployTriggerKind.APPROVAL
    acciones = {e.action for e in entorno["audit"].list_all()}  # type: ignore[attr-defined]
    assert GovernanceAction.DELIVERY_APPROVED in acciones
    assert GovernanceAction.DEPLOY_STARTED in acciones


async def test_aprobar_otro_proyecto_fusiona_pero_no_despliega(
    entorno: dict[str, object],
) -> None:
    entorno["executions"].save_new(_execution(ProjectKey.ERP))  # type: ignore[attr-defined]
    use_case = _approve(entorno, ProjectKey.ERP)

    decision = await use_case.execute(EXEC_ID, approved_by="admin")

    assert decision.outcome is DeliveryOutcome.MERGED
    assert decision.deploy_id is None
    assert entorno["trigger"].disparos == []  # type: ignore[attr-defined]
    ejecucion = entorno["executions"].get(ExecutionId(EXEC_ID))  # type: ignore[attr-defined]
    assert ejecucion.status is ExecutionStatus.MERGED


async def test_rechazar_cierra_el_pr_con_motivo_y_marca_rechazada(
    entorno: dict[str, object],
) -> None:
    entorno["executions"].save_new(_execution(ProjectKey.FACTORY))  # type: ignore[attr-defined]
    provider = ProveedorFalso()
    use_case = RejectDelivery(
        entorno["executions"],  # type: ignore[arg-type]
        entorno["pipelines"],  # type: ignore[arg-type]
        CatalogoDe(_project(ProjectKey.FACTORY, entorno["tmp_path"])),  # type: ignore[arg-type]
        provider,
        entorno["audit"],  # type: ignore[arg-type]
        lambda: FIXED,
    )

    ejecucion = await use_case.execute(
        EXEC_ID, reason="No me convence el enfoque", rejected_by="admin"
    )

    assert ejecucion.status is ExecutionStatus.REJECTED
    assert provider.cerrados == [(7, "No me convence el enfoque")]
    acciones = {e.action for e in entorno["audit"].list_all()}  # type: ignore[attr-defined]
    assert GovernanceAction.DELIVERY_REJECTED in acciones


async def test_aprobar_una_ejecucion_que_no_espera_aprobacion_es_conflicto(
    entorno: dict[str, object],
) -> None:
    entorno["executions"].save_new(  # type: ignore[attr-defined]
        _execution(ProjectKey.FACTORY, status=ExecutionStatus.PREPARED)
    )
    use_case = _approve(entorno, ProjectKey.FACTORY)
    with pytest.raises(ConflictError):
        await use_case.execute(EXEC_ID, approved_by="admin")


def test_despliegue_manual_por_admin(entorno: dict[str, object]) -> None:
    trigger = DisparadorFalso()
    use_case = StartDeploy(
        entorno["deploys"],  # type: ignore[arg-type]
        trigger,
        entorno["audit"],  # type: ignore[arg-type]
        lambda: FIXED,
    )

    deploy = use_case.execute(triggered_by="admin")

    assert deploy.trigger is DeployTriggerKind.MANUAL
    assert trigger.disparos == [deploy.deploy_id]
