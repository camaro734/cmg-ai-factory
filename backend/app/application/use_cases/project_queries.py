"""Casos de uso de consulta del catálogo de proyectos.

Solo hablan con puertos: ni YAML, ni rutas construidas a mano, ni subprocesos.

La clave llega como texto desde HTTP y se convierte **aquí**, no en la capa de
API. Así una clave desconocida es un recurso que no existe (404) y no un
problema de forma de la petición (422): para quien llama, 'marketing' y una
clave válida ausente del catálogo son el mismo caso.
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.project_command import ProjectCommandSet
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.repository_status import RepositoryStatus
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.repository_inspector import RepositoryInspector

# El mensaje es siempre el mismo y no repite lo que envió el cliente: ni rutas,
# ni claves válidas del catálogo, ni la entrada original reflejada.
PROJECT_NOT_FOUND = "No existe el proyecto solicitado."


def _to_project_key(key: str) -> ProjectKey:
    """Convierte texto en ProjectKey. Internamente el tipo sigue siendo fuerte."""
    try:
        return ProjectKey(key)
    except ValueError as exc:
        raise NotFoundError(PROJECT_NOT_FOUND) from exc


class ListProjects:
    def __init__(self, catalog: ProjectCatalog) -> None:
        self._catalog = catalog

    def execute(self) -> tuple[ProjectMetadata, ...]:
        return self._catalog.list_all()


class GetProject:
    def __init__(self, catalog: ProjectCatalog) -> None:
        self._catalog = catalog

    def execute(self, key: str) -> ProjectMetadata:
        project = self._catalog.get(_to_project_key(key))
        if project is None:
            raise NotFoundError(PROJECT_NOT_FOUND)
        return project


class GetRepositoryStatus:
    def __init__(self, catalog: ProjectCatalog, inspector: RepositoryInspector) -> None:
        self._get_project = GetProject(catalog)
        self._inspector = inspector

    def execute(self, key: str) -> RepositoryStatus:
        return self._inspector.inspect(self._get_project.execute(key))


class GetProjectCommands:
    def __init__(self, catalog: ProjectCatalog) -> None:
        self._get_project = GetProject(catalog)

    def execute(self, key: str) -> tuple[ProjectKey, ProjectCommandSet]:
        """Devuelve la clave ya tipada junto a los comandos declarados."""
        project = self._get_project.execute(key)
        return project.key, project.commands
