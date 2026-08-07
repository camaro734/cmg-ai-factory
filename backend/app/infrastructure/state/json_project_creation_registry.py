"""Registro de proyectos creados desde la fábrica, en ficheros JSON.

Un fichero por creación en `/opt/cmg-ai-factory/state/project_creations/`,
nombrado con el slug (ya validado: solo minúsculas, dígitos y guiones, no
puede escapar del directorio). Mismas garantías que el resto de registros
JSON de la fábrica: escritura atómica, permisos restrictivos, marca
`managed_by`, lectura tolerante (ver `json_records.py`).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_command import CommandName, ProjectCommand, ProjectCommandSet
from app.domain.entities.project_scaffold import (
    ProjectCreationStatus,
    RepoVisibility,
    ScaffoldedProject,
    StackTemplate,
)
from app.domain.ports.project_creation_registry import ProjectCreationRegistry
from app.infrastructure.state.json_records import (
    MANAGED_BY,
    read_json_record,
    write_json_record,
)

logger = get_logger(__name__)

RECORD_VERSION = 1


class JsonProjectCreationRegistry(ProjectCreationRegistry):
    def __init__(self, root: Path) -> None:
        self._root = root

    def save(self, project: ScaffoldedProject) -> None:
        write_json_record(self._root, self._path_for(project.slug), self._to_dict(project))

    def list_all(self) -> tuple[ScaffoldedProject, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(
            sorted(
                (registro for registro in registros if registro is not None),
                key=lambda p: p.created_at,
                reverse=True,
            )
        )

    def slug_exists(self, slug: str) -> bool:
        return self._path_for(slug).exists()

    # --- Interno ------------------------------------------------------------

    def _path_for(self, slug: str) -> Path:
        return self._root / f"{slug}.json"

    @staticmethod
    def _to_dict(project: ScaffoldedProject) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "creation_id": project.creation_id,
            "slug": project.slug,
            "name": project.name,
            "description": project.description,
            "stack": project.stack.value,
            "python_version": project.python_version,
            "node_version": project.node_version,
            "repo_visibility": project.repo_visibility.value,
            "repository_url": project.repository_url,
            "scaffold_path": project.scaffold_path,
            "status": project.status.value,
            "created_at": project.created_at.isoformat(),
            "created_by": project.created_by,
            "capabilities": sorted(capability.value for capability in project.capabilities),
            "commands": [
                {"name": command.name.value, "argv": list(command.argv), "workdir": command.workdir}
                for command in project.commands.commands
            ],
            "warnings": list(project.warnings),
        }

    def _load(self, path: Path) -> ScaffoldedProject | None:
        datos: dict[str, Any] | None = read_json_record(path, log_label="registro_de_creacion")
        if datos is None:
            return None

        try:
            return ScaffoldedProject(
                creation_id=str(datos["creation_id"]),
                slug=str(datos["slug"]),
                name=str(datos["name"]),
                description=str(datos["description"]),
                stack=StackTemplate(str(datos["stack"])),
                python_version=str(datos["python_version"]),
                node_version=str(datos["node_version"]),
                repo_visibility=RepoVisibility(str(datos["repo_visibility"])),
                repository_url=(
                    None if datos.get("repository_url") is None else str(datos["repository_url"])
                ),
                scaffold_path=str(datos["scaffold_path"]),
                status=ProjectCreationStatus(str(datos["status"])),
                created_at=datetime.fromisoformat(str(datos["created_at"])),
                created_by=str(datos["created_by"]),
                capabilities=frozenset(
                    Capability(str(c)) for c in datos.get("capabilities", ())
                ),
                commands=ProjectCommandSet(
                    tuple(
                        ProjectCommand(
                            name=CommandName(str(c["name"])),
                            argv=tuple(str(a) for a in c["argv"]),
                            workdir=str(c.get("workdir", ".")),
                        )
                        for c in datos.get("commands", ())
                    )
                ),
                warnings=tuple(str(w) for w in datos.get("warnings", ())),
            )
        except (KeyError, ValueError) as exc:
            logger.warning(
                "registro_de_creacion_invalido", file=path.name, error=type(exc).__name__
            )
            return None
