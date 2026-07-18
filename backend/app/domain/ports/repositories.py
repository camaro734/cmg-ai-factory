"""Puertos de persistencia (interfaces).

El dominio define qué necesita; la infraestructura decide cómo se cumple.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.project import Project
from app.domain.entities.task import Task


class ProjectRepository(ABC):
    """Acceso de solo lectura al catálogo de proyectos gestionados."""

    @abstractmethod
    def list_all(self) -> list[Project]: ...

    @abstractmethod
    def get_by_key(self, key: str) -> Project | None: ...


class TaskRepository(ABC):
    """Persistencia de tareas. Sin implementación: no hay base de datos todavía."""

    @abstractmethod
    def add(self, task: Task) -> None: ...

    @abstractmethod
    def get_by_id(self, task_id: str) -> Task | None: ...

    @abstractmethod
    def list_by_project(self, project_key: str) -> list[Task]: ...
