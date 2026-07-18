"""Puertos de persistencia (interfaces).

El catálogo de proyectos NO está aquí: vive en `ports/project_catalog.py`, que
es su única vía de acceso (ADR 0006).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.task import Task


class TaskRepository(ABC):
    """Persistencia de tareas. Sin implementación: no hay base de datos todavía."""

    @abstractmethod
    def add(self, task: Task) -> None: ...

    @abstractmethod
    def get_by_id(self, task_id: str) -> Task | None: ...

    @abstractmethod
    def list_by_project(self, project_key: str) -> list[Task]: ...
