"""Caso de uso: listar los proyectos gestionados."""

from __future__ import annotations

from app.domain.entities.project import Project
from app.domain.ports.repositories import ProjectRepository


class ListProjects:
    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def execute(self) -> list[Project]:
        return sorted(self._repository.list_all(), key=lambda p: p.key)
