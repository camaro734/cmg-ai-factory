"""Caso de uso: convertir una WorkRequest en un ExecutionPlan.

Planifica, no ejecuta. El Orchestrator v1 no llama a ningún LLM, no toca
repositorios externos y no crea ramas en ERP ni en telemetría.
"""

from __future__ import annotations

from app.domain.entities.execution_plan import (
    ExecutionPlan,
    PlanStep,
    PlanStepKind,
    RiskLevel,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.services import planning_rules


def _proposed_steps(project: ProjectKey, description: str) -> tuple[PlanStep, ...]:
    """Pasos derivados del flujo obligatorio de AGENTS.md.

    Cada paso lleva un código estable (`kind`) además del texto. El texto es
    para leerlo; el código es lo único que se persiste y se expone después,
    porque el paso de implementación incrusta la petición del usuario.
    """
    steps = (
        (
            f"Crear la rama ai/<tipo>/<descripcion> en el proyecto '{project}'.",
            PlanStepKind.PREPARE_WORKSPACE,
        ),
        ("Crear un worktree independiente para la rama.", PlanStepKind.PREPARE_WORKSPACE),
        ("Ejecutar scripts/preflight.sh sobre el worktree.", PlanStepKind.SECURITY_PRECHECK),
        (
            f"Analizar e implementar el cambio solicitado: {description.strip()}",
            PlanStepKind.IMPLEMENT_CHANGE,
        ),
        ("Ejecutar las pruebas del proyecto.", PlanStepKind.RUN_VERIFICATIONS),
        ("Generar el informe en reports/.", PlanStepKind.GENERATE_REPORT),
        ("Abrir un Pull Request.", PlanStepKind.OPEN_PULL_REQUEST),
        ("Esperar la aprobación humana del Pull Request.", PlanStepKind.HUMAN_REVIEW),
    )
    return tuple(
        PlanStep(order=index, description=text, kind=kind)
        for index, (text, kind) in enumerate(steps, 1)
    )


class PlanWorkRequest:
    def __init__(self, catalog: ProjectCatalog) -> None:
        self._catalog = catalog

    def execute(self, request: WorkRequest, *, unblocked: bool = False) -> ExecutionPlan:
        assessment = planning_rules.assess(
            request.description,
            request.project_hint,
            unblocked=unblocked,
            visual_override=request.visual_override,
            research_override=request.research_override,
        )
        rationale = list(assessment.rationale)

        # El catálogo de proyectos es la única fuente de verdad.
        if self._catalog.get(assessment.project) is None:
            rationale.append(
                f"El proyecto '{assessment.project}' no está en config/projects.yaml; "
                "se requiere aprobación humana antes de continuar."
            )
            risk = max(assessment.risk, RiskLevel.MEDIUM, key=_risk_order)
        else:
            risk = assessment.risk

        blocked = risk is RiskLevel.BLOCKED
        # El catálogo pudo elevar a MEDIUM un riesgo LOW: la categoría de bloqueo
        # solo tiene sentido si el plan sigue bloqueado tras esa elevación.
        block_category = assessment.block_category if blocked else None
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
            affected_areas=assessment.affected_areas,
            required_security_measures=assessment.required_security_measures,
            classification_rule=assessment.classification_rule,
            block_category=block_category,
            visual=assessment.visual,
            research=assessment.research,
        )


_RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
    RiskLevel.BLOCKED: 3,
}


def _risk_order(risk: RiskLevel) -> int:
    return _RISK_ORDER[risk]
