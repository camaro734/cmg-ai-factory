"""Metadatos de un proyecto gestionado. Entidad central del catálogo.

`config/projects.yaml` es la única fuente de verdad (ver ADR 0006): ningún otro
módulo debe leer ese fichero.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from app.domain.entities.agent import AgentRole
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import CommandName, ProjectCommandSet
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError

# Ninguna ruta del catálogo puede salir de aquí.
ALLOWED_ROOT = Path("/opt/cmg-ai-factory")

# Formato SSH admitido: git@<host>:<owner>/<repo>.git
#
# El host es un alias de ~/.ssh/config (github-erp, github-telemetry...), no
# necesariamente 'github.com'. Exigir 'github.com' rechazaría los repositorios
# reales de CMG, que se acceden por alias.
SSH_REPOSITORY = re.compile(
    r"^git@[A-Za-z0-9][A-Za-z0-9.\-]*:[A-Za-z0-9][A-Za-z0-9._\-]*/"
    r"[A-Za-z0-9][A-Za-z0-9._\-]*\.git$"
)


@dataclass(frozen=True, slots=True)
class ProjectToolchain:
    """Herramientas del proyecto, declaradas explícitamente.

    Nada se infiere: si un campo está vacío es porque el repositorio no lo tiene
    configurado, y eso es información útil, no un dato que falte.
    """

    package_managers: tuple[str, ...] = ()
    test_framework: str | None = None
    linter: str | None = None
    type_checker: str | None = None
    python_version: str | None = None
    node_version: str | None = None

    def __post_init__(self) -> None:
        valores = [
            *self.package_managers,
            self.test_framework,
            self.linter,
            self.type_checker,
            self.python_version,
            self.node_version,
        ]
        if any(valor is not None and not valor.strip() for valor in valores):
            raise DomainValidationError("El toolchain tiene valores en blanco.")


@dataclass(frozen=True, slots=True)
class PreferredAgent:
    """Agente preferido para un rol en este proyecto.

    Preparado para el futuro Task Runner y la integración multi-LLM. En este
    hito es solo metadato: nada lo consume todavía.
    """

    role: AgentRole
    provider: str
    model: str

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.model.strip():
            raise DomainValidationError(
                f"El agente preferido para '{self.role}' necesita proveedor y modelo."
            )


@dataclass(frozen=True, slots=True)
class ProjectMetadata:
    key: ProjectKey
    name: str
    local_path: Path
    workspace_path: Path
    repository: str
    default_branch: str
    production_access: bool = False
    languages: tuple[str, ...] = ()
    frameworks: tuple[str, ...] = ()
    uses_docker: bool = False
    commands: ProjectCommandSet = field(default_factory=ProjectCommandSet)
    capabilities: ProjectCapabilities = field(
        default_factory=lambda: ProjectCapabilities(frozenset())
    )
    toolchain: ProjectToolchain = field(default_factory=ProjectToolchain)
    preferred_agents: tuple[PreferredAgent, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise DomainValidationError(f"El proyecto '{self.key}' necesita un nombre.")

        if not self.default_branch.strip():
            raise DomainValidationError(f"El proyecto '{self.key}' necesita una rama principal.")

        if self.production_access:
            # Invariante de docs/SECURITY_POLICY.md.
            raise DomainValidationError(
                f"El proyecto '{self.key}' declara acceso a producción, "
                "prohibido por la política de seguridad."
            )

        self._validate_path(self.local_path, "local_path")
        self._validate_path(self.workspace_path, "workspace_path")

        if not SSH_REPOSITORY.match(self.repository):
            raise DomainValidationError(
                f"El repositorio de '{self.key}' no tiene formato SSH 'git@host:owner/repo.git'."
            )

        roles = [agente.role for agente in self.preferred_agents]
        if len(set(roles)) != len(roles):
            raise DomainValidationError(
                f"El proyecto '{self.key}' repite un rol en preferred_agents."
            )

        if self.capabilities.has(Capability.RUN_TESTS) and not self.toolchain.test_framework:
            raise DomainValidationError(
                f"El proyecto '{self.key}' declara 'run_tests' pero su toolchain "
                "no indica framework de pruebas."
            )

        self.capabilities.validate_against(
            has_local_path=True,
            has_workspace_path=True,
            has_repository=bool(self.repository),
            production_access=self.production_access,
            commands=self.commands,
            project_key=self.key.value,
        )

    def _validate_path(self, path: Path, field_name: str) -> None:
        if not path.is_absolute():
            raise DomainValidationError(f"La {field_name} de '{self.key}' debe ser absoluta.")

        # os.path.normpath vía Path: resuelve '..' sin tocar el disco, para que
        # un enlace simbólico inexistente no impida validar.
        normalizada = Path(path.as_posix()).resolve(strict=False)
        if not normalizada.is_relative_to(ALLOWED_ROOT):
            raise DomainValidationError(
                f"La {field_name} de '{self.key}' está fuera de {ALLOWED_ROOT}."
            )

    def has_command(self, name: CommandName) -> bool:
        return self.commands.has(name)
