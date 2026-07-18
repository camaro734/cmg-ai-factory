"""Schemas de entrada/salida de la API v1.

Separados de las entidades del dominio a propósito: el contrato HTTP puede
evolucionar sin arrastrar al dominio, y así se controla qué se expone.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.domain.entities.project import Project


class HealthResponse(BaseModel):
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
