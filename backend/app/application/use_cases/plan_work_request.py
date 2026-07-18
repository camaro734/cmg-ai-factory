"""Caso de uso: convertir una WorkRequest en un ExecutionPlan.

Planifica, no ejecuta. El Orchestrator v1 no llama a ningún LLM, no toca
repositorios externos y no crea ramas en ERP ni en telemetría.
"""

from __future__ import annotations

from app.domain.entities.execution_plan import (
    ExecutionPlan,
    PlanStep,
    ProjectKey,
    RiskLevel,
)
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.repositories import ProjectRepository
from app.domain.services import planning_rules


def _proposed_steps(project: ProjectKey, description: str) -> tuple[PlanStep, ...]:
    """Pasos derivados del flujo obligatorio de AGENTS.md."""
    steps = (
        f"Crear la rama ai/<tipo>/<descripcion> en el proyecto '{project}'.",
        "Crear un worktree independiente para la rama.",
        "Ejecutar scripts/preflight.sh sobre el worktree.",
        f"Analizar e implementar el cambio solicitado: {description.strip()}",
        "Ejecutar las pruebas del proyecto.",
        "Generar el informe en reports/.",
        "Abrir un Pull Request.",
        "Esperar la aprobación humana del Pull Request.",
    )
    return tuple(PlanStep(order=index, description=text) for index, text in enumerate(steps, 1))


class PlanWorkRequest:
    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self, request: WorkRequest) -> ExecutionPlan:
        assessment = planning_rules.assess(request.description, request.project_hint)
        rationale = list(assessment.rationale)

        # El catálogo de proyectos es la única fuente de verdad.
        if self._repository.get_by_key(assessment.project.value) is None:
            rationale.append(
                f"El proyecto '{assessment.project}' no está en config/projects.yaml; "
                "se requiere aprobación humana antes de continuar."
            )
            risk = max(assessment.risk, RiskLevel.MEDIUM, key=_risk_order)
        else:
            risk = assessment.risk

        blocked = risk is RiskLevel.BLOCKED
        return ExecutionPlan(
            work_request_id=request.id,
            project=assessment.project,
            agent=assessment.agent,
            provider=assessment.provider,
            model=assessment.model,
            risk=risk,
            steps=() if blocked else _proposed_steps(assessment.project, request.description),
            requires_human_approval=risk is not RiskLevel.LOW,
            rationale=tuple(rationale),
            unblock_condition=assessment.unblock_condition,
        )


_RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
    RiskLevel.BLOCKED: 3,
}


def _risk_order(risk: RiskLevel) -> int:
    return _RISK_ORDER[risk]
