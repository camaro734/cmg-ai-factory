"""Convivencia del planner determinista y el CTO (ADR 0013).

El planner determinista **no se sustituye**. Sigue clasificando cada petición sin
LLM. Solo cuando clasifica una petición como **ambigua** —y por esa razón elige
el rol CTO— se invoca al agente CTO para que la descomponga en tareas concretas.
Y la salida del CTO **no se ejecuta a ciegas**: cada tarea que propone vuelve a
pasar por el mismo `PlanWorkRequest` y las mismas `planning_rules` que cualquier
otra petición. El CTO propone; el planner determinista sigue teniendo la última
palabra sobre riesgo, agente y aprobación.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import ExecutionPlan
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.role_agent import RoleAgent, RoleAgentContext, TaskBreakdown


@dataclass(frozen=True, slots=True)
class CtoAssistedPlan:
    """Resultado de planificar con ayuda del CTO cuando la petición es ambigua.

    `breakdown` y `task_plans` son vacíos cuando la petición **no** era ambigua:
    en ese caso el planner determinista basta por sí solo y el CTO ni se invoca.
    """

    original: ExecutionPlan
    breakdown: TaskBreakdown | None
    task_plans: tuple[ExecutionPlan, ...]

    @property
    def used_cto(self) -> bool:
        return self.breakdown is not None


class DecomposeAmbiguousRequest:
    """Planifica una petición; si es ambigua, la descompone con el CTO y re-planifica."""

    def __init__(self, planner: PlanWorkRequest, cto: RoleAgent[TaskBreakdown]) -> None:
        self._planner = planner
        self._cto = cto

    async def execute(self, request: WorkRequest) -> CtoAssistedPlan:
        original = self._planner.execute(request)

        # "Ambigua" es exactamente lo que hace que el planner determinista elija
        # el rol CTO (ver `planning_rules._select_agent`). No se duplica el
        # criterio aquí: se reutiliza el del planner.
        if original.agent is not AgentRole.CTO:
            return CtoAssistedPlan(original=original, breakdown=None, task_plans=())

        breakdown = await self._cto.run(
            RoleAgentContext(request=request, project=request.project_hint)
        )

        # Las estimaciones `visual` (ADR 0019) y `research` (ADR 0020) del CTO
        # viajan como preferencia a la re-planificación: informativas, el planner
        # determinista las re-evalúa con su heurística y tiene la última palabra,
        # igual que con el riesgo.
        task_plans = tuple(
            self._planner.execute(
                WorkRequest(
                    id=f"{request.id}-cto-{indice}",
                    description=tarea.description,
                    project_hint=tarea.project,
                    visual_override=tarea.visual or None,
                    research_override=tarea.research or None,
                )
            )
            for indice, tarea in enumerate(breakdown.tasks, 1)
        )
        return CtoAssistedPlan(original=original, breakdown=breakdown, task_plans=task_plans)
