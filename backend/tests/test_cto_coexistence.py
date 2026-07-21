"""Convivencia del planner determinista y el CTO (ADR 0013).

El CTO no sustituye al planner: solo entra cuando el planner clasifica la
petición como ambigua, y su salida vuelve a pasar por las mismas
`planning_rules`. Aquí se comprueba justo eso, con un CTO falso para no depender
de ningún proveedor.
"""

from __future__ import annotations

from app.application.use_cases.decompose_ambiguous_request import DecomposeAmbiguousRequest
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.role_agent import (
    ProposedTask,
    RoleAgent,
    RoleAgentContext,
    TaskBreakdown,
    TaskType,
)


class _FakeCto(RoleAgent[TaskBreakdown]):
    """CTO de mentira: devuelve una descomposición fija y cuenta invocaciones."""

    role = AgentRole.CTO

    def __init__(self, breakdown: TaskBreakdown) -> None:
        self._breakdown = breakdown
        self.calls = 0

    async def run(self, context: RoleAgentContext) -> TaskBreakdown:
        self.calls += 1
        return self._breakdown


def _breakdown() -> TaskBreakdown:
    return TaskBreakdown(
        tasks=(
            # El CTO estima HIGH, pero el planner re-evaluará la descripción y
            # decidirá por su cuenta: es una tarea rutinaria sobre código.
            ProposedTask(
                project=ProjectKey.ERP,
                type=TaskType.FIX,
                estimated_risk=RiskLevel.HIGH,
                description="corrige el mensaje de error del formulario en el erp",
            ),
            ProposedTask(
                project=ProjectKey.ERP,
                type=TaskType.DOCS,
                estimated_risk=RiskLevel.LOW,
                description="documenta el modulo de presupuestos del erp",
            ),
        )
    )


async def test_una_peticion_ambigua_invoca_al_cto_y_re_planifica(
    planificador: PlanWorkRequest,
) -> None:
    cto = _FakeCto(_breakdown())
    caso = DecomposeAmbiguousRequest(planificador, cto)

    # Sin un verbo de acción concreto: el planner determinista la marca ambigua
    # y elige el rol CTO.
    peticion = WorkRequest(id="wr-ambigua", description="necesito ayuda con el proyecto")
    resultado = await caso.execute(peticion)

    assert resultado.original.agent is AgentRole.CTO
    assert cto.calls == 1
    assert resultado.used_cto
    assert resultado.breakdown is not None
    assert len(resultado.task_plans) == 2

    # La clave de la convivencia: el riesgo de cada tarea lo fija el planner
    # determinista al re-evaluar la descripción, NO la estimación del CTO.
    primera = resultado.task_plans[0]
    assert primera.risk is RiskLevel.LOW  # el planner rebaja el HIGH que estimó el CTO


async def test_una_peticion_concreta_no_invoca_al_cto(
    planificador: PlanWorkRequest,
) -> None:
    cto = _FakeCto(_breakdown())
    caso = DecomposeAmbiguousRequest(planificador, cto)

    peticion = WorkRequest(id="wr-concreta", description="corrige un typo en el readme del erp")
    resultado = await caso.execute(peticion)

    assert resultado.original.agent is not AgentRole.CTO
    assert cto.calls == 0
    assert not resultado.used_cto
    assert resultado.task_plans == ()
