"""La fase visible de una ejecución nunca esconde que espera a una persona.

Incidencia del 2026-08-06: un pipeline terminó y quedó en `awaiting_approval`
(los cambios en su Pull Request, a la espera del administrador), pero la vista
agregada lo resumía como `completed`. El administrador vio "Completada", creyó
que no había nada que hacer, y nadie aprobó nada. Las otras dos pausas humanas
del pipeline (investigación y diseño) ni siquiera se contemplaban: caían en
ramas que asumen `PREPARED`.

Estos tests fijan el contrato de `run_status_rules.compute` para los estados
del pipeline: en curso se ve ejecutando, y CUALQUIER pausa a la espera de una
persona se ve `awaiting_approval`, nunca `completed` ni `pending`.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.execution import ExecutionId, ExecutionRecord, ExecutionStatus
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.run_status import RunPhase
from app.domain.entities.workspace import WorkspaceId
from app.domain.services import run_status_rules

AHORA = datetime(2026, 8, 6, 13, 37, tzinfo=UTC)


def _ejecucion(status: ExecutionStatus) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=ExecutionId("exec--prueba--0123456789ab"),
        work_request_id="wr-1",
        project_key=ProjectKey.FACTORY,
        agent=AgentRole.DEVELOPER,
        risk=RiskLevel.HIGH,
        requires_human_approval=True,
        steps=(),
        step_count=0,
        plan_fingerprint="huella",
        description_digest="digest",
        branch=AiBranch("ai/task/prueba"),
        status=status,
        created_at=AHORA,
        created_by="carlos",
        updated_at=AHORA,
        workspace_id=WorkspaceId("factory--task-prueba--0123456789ab"),
    )


@pytest.mark.parametrize(
    "status",
    [
        ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
        ExecutionStatus.AWAITING_DESIGN_APPROVAL,
        ExecutionStatus.AWAITING_APPROVAL,
    ],
)
def test_una_pausa_humana_se_ve_como_awaiting_approval(status: ExecutionStatus) -> None:
    resultado = run_status_rules.compute(_ejecucion(status), None, None)

    assert resultado.phase is RunPhase.AWAITING_APPROVAL
    assert resultado.error is None


def test_una_pausa_humana_jamas_se_ve_completada() -> None:
    resultado = run_status_rules.compute(_ejecucion(ExecutionStatus.AWAITING_APPROVAL), None, None)

    assert resultado.phase is not RunPhase.COMPLETED


def test_un_pipeline_en_curso_se_ve_ejecutando() -> None:
    resultado = run_status_rules.compute(_ejecucion(ExecutionStatus.RUNNING_PIPELINE), None, None)

    assert resultado.phase is RunPhase.RUNNING_AGENT


def test_la_aprobacion_previa_sigue_siendo_waiting_approval() -> None:
    """La pausa ANTES de ejecutar (aprobar el plan) es otra fase distinta: el
    trabajo aún no está hecho. No se confunden."""
    from dataclasses import replace

    registro = replace(
        _ejecucion(ExecutionStatus.PENDING_APPROVAL), workspace_id=None
    )  # aún no hay workspace
    resultado = run_status_rules.compute(registro, None, None)

    assert resultado.phase is RunPhase.WAITING_APPROVAL
