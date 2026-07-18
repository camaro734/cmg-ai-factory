"""Schemas de entrada/salida de la API v1.

Separados de las entidades del dominio a propósito: el contrato HTTP puede
evolucionar sin arrastrar al dominio, y así se controla qué se expone.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import ExecutionPlan, ProjectKey, RiskLevel
from app.domain.entities.project import Project


class HealthResponse(BaseModel):
    """Respuesta pública: nada más que el estado."""

    status: str


class StatusResponse(BaseModel):
    """Respuesta autenticada, con los detalles de la instancia."""

    status: str
    version: str
    environment: str


class ProjectResponse(BaseModel):
    key: str
    repository: str
    workspaces: str
    default_branch: str
    production_access: bool

    @classmethod
    def from_entity(cls, project: Project) -> ProjectResponse:
        return cls(
            key=project.key,
            repository=str(project.repository),
            workspaces=str(project.workspaces),
            default_branch=project.default_branch,
            production_access=project.production_access,
        )


class ProjectListResponse(BaseModel):
    projects: list[ProjectResponse]


class PlanRequest(BaseModel):
    # Se recortan los espacios antes de validar: sin esto, una descripción de
    # solo espacios superaba min_length y reventaba después en la invariante del
    # dominio, devolviendo un 500 en lugar de un 422.
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    project_hint: ProjectKey | None = None
    request_id: str | None = None


class PlanStepResponse(BaseModel):
    order: int
    description: str


class ExecutionPlanResponse(BaseModel):
    work_request_id: str
    project: ProjectKey
    agent: AgentRole
    provider: str
    model: str
    risk: RiskLevel
    requires_human_approval: bool
    steps: list[PlanStepResponse]
    rationale: list[str]
    unblock_condition: str | None

    @classmethod
    def from_entity(cls, plan: ExecutionPlan) -> ExecutionPlanResponse:
        return cls(
            work_request_id=plan.work_request_id,
            project=plan.project,
            agent=plan.agent,
            provider=plan.provider,
            model=plan.model,
            risk=plan.risk,
            requires_human_approval=plan.requires_human_approval,
            steps=[
                PlanStepResponse(order=step.order, description=step.description)
                for step in plan.steps
            ],
            rationale=list(plan.rationale),
            unblock_condition=plan.unblock_condition,
        )
