"""Schemas de la creación de proyectos nuevos desde cero.

Ninguna respuesta lleva `scaffold_path` (dato de la máquina, mismo criterio que
`local_path`/`workspace_path` en el catálogo) ni ninguna credencial: el estado
del cofre que expone `NewProjectConfigResponse` es metadato no sensible
(propietario del repositorio, si hay sesión disponible), nunca un token.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.domain.entities.project_scaffold import (
    NewProjectRequest,
    ProjectCreationStatus,
    RepoVisibility,
    ScaffoldedProject,
    StackTemplate,
)

Slug = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=40)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Version = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]


class CreateProjectRequest(BaseModel):
    slug: Slug
    name: Name
    description: Description = ""
    stack: StackTemplate
    python_version: Version = "3.12"
    node_version: Version = "22"
    repo_visibility: RepoVisibility = RepoVisibility.PRIVATE

    def to_domain(self) -> NewProjectRequest:
        return NewProjectRequest(
            slug=self.slug,
            name=self.name,
            description=self.description,
            stack=self.stack,
            python_version=self.python_version,
            node_version=self.node_version,
            repo_visibility=self.repo_visibility,
        )


class ScaffoldedProjectResponse(BaseModel):
    creation_id: str
    slug: str
    name: str
    description: str
    stack: StackTemplate
    python_version: str
    node_version: str
    repo_visibility: RepoVisibility
    repository_url: str | None
    status: ProjectCreationStatus
    created_at: datetime
    created_by: str
    warnings: list[str]

    @classmethod
    def from_entity(cls, project: ScaffoldedProject) -> ScaffoldedProjectResponse:
        return cls(
            creation_id=project.creation_id,
            slug=project.slug,
            name=project.name,
            description=project.description,
            stack=project.stack,
            python_version=project.python_version,
            node_version=project.node_version,
            repo_visibility=project.repo_visibility,
            repository_url=project.repository_url,
            status=project.status,
            created_at=project.created_at,
            created_by=project.created_by,
            warnings=list(project.warnings),
        )


class ProjectCreationListResponse(BaseModel):
    projects: list[ScaffoldedProjectResponse]


class NewProjectConfigResponse(BaseModel):
    """Estado del cofre para la creación de repositorios remotos. Solo lectura:
    ni la organización ni la disponibilidad de la sesión son secretos."""

    repository_creation_available: bool
    repo_owner: str | None
    default_python_version: str
    default_node_version: str
