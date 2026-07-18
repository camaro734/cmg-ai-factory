"""Adaptador de ProjectRepository respaldado por config/projects.yaml.

Es de solo lectura y el fichero se carga una vez al arrancar, de modo que un
YAML corrupto impide el arranque en lugar de fallar en la primera petición.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.core.exceptions import ConfigurationError
from app.domain.entities.project import Project
from app.domain.ports.repositories import ProjectRepository


class YamlProjectRepository(ProjectRepository):
    def __init__(self, config_path: Path) -> None:
        self._projects = _parse(config_path)

    def list_all(self) -> list[Project]:
        return list(self._projects.values())

    def get_by_key(self, key: str) -> Project | None:
        return self._projects.get(key)


def _parse(config_path: Path) -> dict[str, Project]:
    try:
        raw: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"No se puede leer {config_path}: {exc}") from exc

    if not isinstance(raw, dict) or "projects" not in raw:
        raise ConfigurationError(f"{config_path} debe contener una clave 'projects'.")

    entries = raw["projects"]
    if not isinstance(entries, dict):
        raise ConfigurationError("'projects' debe ser un mapa de clave -> configuración.")

    projects: dict[str, Project] = {}
    for key, values in entries.items():
        if not isinstance(values, dict):
            raise ConfigurationError(f"La configuración del proyecto '{key}' debe ser un mapa.")
        try:
            projects[key] = Project(
                key=key,
                repository=Path(values["repository"]),
                workspaces=Path(values["workspaces"]),
                default_branch=values.get("default_branch", "main"),
                production_access=bool(values.get("production_access", False)),
            )
        except KeyError as exc:
            raise ConfigurationError(f"Falta el campo {exc} en el proyecto '{key}'.") from exc
        except ValueError as exc:
            raise ConfigurationError(f"Proyecto '{key}' inválido: {exc}") from exc

    return projects
