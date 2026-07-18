"""Puerto de inspección de repositorios locales.

Contrato de SOLO LECTURA. Ninguna implementación puede hacer checkout, fetch,
pull, push, crear ramas, tocar el índice ni manipular worktrees.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.repository_status import RepositoryStatus


class RepositoryInspector(ABC):
    @abstractmethod
    def inspect(self, project: ProjectMetadata) -> RepositoryStatus:
        """Estado del repositorio del proyecto.

        No debe lanzar por un repositorio ausente o roto: eso se refleja en los
        campos y en `warnings`.
        """
