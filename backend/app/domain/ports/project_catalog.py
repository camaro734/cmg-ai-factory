"""Puerto del catálogo de proyectos.

Única vía de acceso a los metadatos de proyecto. Ningún caso de uso debe leer
YAML ni construir rutas por su cuenta.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata


class ProjectCatalog(ABC):
    @abstractmethod
    def list_all(self) -> tuple[ProjectMetadata, ...]: ...

    @abstractmethod
    def get(self, key: ProjectKey) -> ProjectMetadata | None: ...
