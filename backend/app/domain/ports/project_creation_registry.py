"""Puerto del registro de proyectos creados desde la fábrica.

Distinto de `ProjectCatalog` (solo lectura de `config/projects.yaml`, ADR
0006): este registro es del lado de la ESCRITURA de la fase de creación —qué
se ha generado, cuándo y por quién— y vive fuera del árbol versionado de la
plataforma, con el mismo criterio que el resto de registros de estado de la
fábrica (workspaces, ejecuciones, entregas...).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.project_scaffold import ScaffoldedProject


class ProjectCreationRegistry(ABC):
    @abstractmethod
    def save(self, project: ScaffoldedProject) -> None: ...

    @abstractmethod
    def list_all(self) -> tuple[ScaffoldedProject, ...]: ...

    @abstractmethod
    def slug_exists(self, slug: str) -> bool:
        """True si ya hay un proyecto creado desde la fábrica con ese slug."""
