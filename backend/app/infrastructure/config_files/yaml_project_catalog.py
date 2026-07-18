"""Catálogo de proyectos respaldado por config/projects.yaml.

**Este es el único módulo de la plataforma que lee ese fichero** (ADR 0006).

Se carga entero al arrancar: un catálogo inválido impide construir la
aplicación en vez de fallar en la primera petición.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.core.exceptions import ConfigurationError
from app.domain.entities.agent import AgentRole
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import CommandName, ProjectCommand, ProjectCommandSet
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import (
    PreferredAgent,
    ProjectMetadata,
    ProjectToolchain,
)
from app.domain.exceptions import DomainValidationError
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.services.command_policy import validate_command

SUPPORTED_VERSION = 1


class YamlProjectCatalog(ProjectCatalog):
    def __init__(self, config_path: Path) -> None:
        self._projects = _parse(config_path)

    def list_all(self) -> tuple[ProjectMetadata, ...]:
        return tuple(self._projects[key] for key in sorted(self._projects, key=lambda k: k.value))

    def get(self, key: ProjectKey) -> ProjectMetadata | None:
        return self._projects.get(key)


def _parse(config_path: Path) -> dict[ProjectKey, ProjectMetadata]:
    try:
        raw: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"No se puede leer {config_path}: {exc}") from exc

    if not isinstance(raw, dict) or "projects" not in raw:
        raise ConfigurationError(f"{config_path} debe contener una clave 'projects'.")

    version = raw.get("version")
    if version != SUPPORTED_VERSION:
        raise ConfigurationError(
            f"{config_path} declara version={version!r}; se esperaba {SUPPORTED_VERSION}."
        )

    entries = raw["projects"]
    if not isinstance(entries, dict):
        raise ConfigurationError("'projects' debe ser un mapa de clave -> configuración.")

    projects: dict[ProjectKey, ProjectMetadata] = {}
    for key, values in entries.items():
        if not isinstance(values, dict):
            raise ConfigurationError(f"La configuración del proyecto '{key}' debe ser un mapa.")

        try:
            project_key = ProjectKey(key)
        except ValueError as exc:
            conocidas = ", ".join(p.value for p in ProjectKey)
            raise ConfigurationError(
                f"Clave de proyecto desconocida: '{key}'. Válidas: {conocidas}."
            ) from exc

        if project_key in projects:
            raise ConfigurationError(f"El proyecto '{key}' está duplicado en el catálogo.")

        projects[project_key] = _build_project(project_key, values, config_path)

    if not projects:
        raise ConfigurationError(f"{config_path} no declara ningún proyecto.")

    return projects


def _build_project(key: ProjectKey, values: dict[str, Any], config_path: Path) -> ProjectMetadata:
    try:
        commands = _build_commands(values.get("allowed_commands") or {})
        metadata = ProjectMetadata(
            key=key,
            name=str(values["name"]),
            local_path=Path(str(values["local_path"])),
            workspace_path=Path(str(values["workspace_path"])),
            repository=str(values["repository"]),
            default_branch=str(values["default_branch"]),
            production_access=bool(values.get("production_access", False)),
            languages=_string_tuple(values.get("languages")),
            frameworks=_string_tuple(values.get("frameworks")),
            uses_docker=bool(values.get("uses_docker", False)),
            commands=commands,
            capabilities=_build_capabilities(values.get("capabilities")),
            toolchain=_build_toolchain(values.get("toolchain") or {}),
            preferred_agents=_build_preferred_agents(values.get("preferred_agents") or []),
        )
    except KeyError as exc:
        raise ConfigurationError(
            f"Falta el campo {exc} en el proyecto '{key}' de {config_path}."
        ) from exc
    except DomainValidationError as exc:
        raise ConfigurationError(f"Proyecto '{key}' inválido: {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"Proyecto '{key}' inválido: {exc}") from exc

    return metadata


def _string_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigurationError("Se esperaba una lista de cadenas.")
    return tuple(str(item) for item in value)


def _build_commands(raw: Any) -> ProjectCommandSet:
    if not isinstance(raw, dict):
        raise ConfigurationError("'allowed_commands' debe ser un mapa.")

    commands: list[ProjectCommand] = []
    for name, spec in raw.items():
        try:
            command_name = CommandName(name)
        except ValueError as exc:
            conocidos = ", ".join(c.value for c in CommandName)
            raise ConfigurationError(
                f"Comando desconocido: '{name}'. Válidos: {conocidos}."
            ) from exc

        if not isinstance(spec, dict) or "argv" not in spec:
            raise ConfigurationError(f"El comando '{name}' debe declarar 'argv'.")

        argv = spec["argv"]
        if isinstance(argv, str):
            # Error habitual y peligroso: una cadena de shell en vez de una lista.
            raise ConfigurationError(
                f"El comando '{name}' declara 'argv' como cadena. "
                "Debe ser una lista de argumentos, p. ej. ['pytest', '-q']."
            )
        if not isinstance(argv, list):
            raise ConfigurationError(f"El 'argv' de '{name}' debe ser una lista.")

        command = ProjectCommand(
            name=command_name,
            argv=tuple(str(token) for token in argv),
            workdir=str(spec.get("workdir", ".")),
        )
        validate_command(command)
        commands.append(command)

    return ProjectCommandSet(tuple(commands))


def _build_capabilities(raw: Any) -> ProjectCapabilities:
    if raw is None:
        return ProjectCapabilities(frozenset())
    if not isinstance(raw, list):
        raise ConfigurationError("'capabilities' debe ser una lista.")

    declared: set[Capability] = set()
    for item in raw:
        try:
            declared.add(Capability(str(item)))
        except ValueError as exc:
            conocidas = ", ".join(c.value for c in Capability)
            raise ConfigurationError(
                f"Capacidad desconocida: '{item}'. Válidas: {conocidas}."
            ) from exc

    return ProjectCapabilities(frozenset(declared))


def _build_toolchain(raw: Any) -> ProjectToolchain:
    if not isinstance(raw, dict):
        raise ConfigurationError("'toolchain' debe ser un mapa.")

    permitidos = {
        "package_managers",
        "test_framework",
        "linter",
        "type_checker",
        "python_version",
        "node_version",
    }
    desconocidos = set(raw) - permitidos
    if desconocidos:
        raise ConfigurationError(
            f"Campos desconocidos en 'toolchain': {', '.join(sorted(desconocidos))}."
        )

    return ProjectToolchain(
        package_managers=_string_tuple(raw.get("package_managers")),
        test_framework=_optional_str(raw.get("test_framework")),
        linter=_optional_str(raw.get("linter")),
        type_checker=_optional_str(raw.get("type_checker")),
        python_version=_optional_str(raw.get("python_version")),
        node_version=_optional_str(raw.get("node_version")),
    )


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _build_preferred_agents(raw: Any) -> tuple[PreferredAgent, ...]:
    if not isinstance(raw, list):
        raise ConfigurationError("'preferred_agents' debe ser una lista.")

    agents: list[PreferredAgent] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigurationError("Cada entrada de 'preferred_agents' debe ser un mapa.")
        try:
            role = AgentRole(str(item["role"]))
        except KeyError as exc:
            raise ConfigurationError("Falta 'role' en una entrada de 'preferred_agents'.") from exc
        except ValueError as exc:
            conocidos = ", ".join(r.value for r in AgentRole)
            raise ConfigurationError(
                f"Rol de agente desconocido: '{item['role']}'. Válidos: {conocidos}."
            ) from exc

        try:
            agents.append(
                PreferredAgent(
                    role=role,
                    provider=str(item["provider"]),
                    model=str(item["model"]),
                )
            )
        except KeyError as exc:
            raise ConfigurationError(
                f"Falta el campo {exc} en el agente preferido '{role}'."
            ) from exc

    return tuple(agents)
