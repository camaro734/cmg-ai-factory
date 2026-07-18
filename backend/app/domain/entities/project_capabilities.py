"""Capacidades declaradas de un proyecto.

Una capacidad solo puede declararse si existe la configuración que la hace
posible. Declarar `run_tests` en un proyecto sin comando de pruebas sería una
promesa que el sistema no puede cumplir, y peor: alguien planificaría contando
con ella.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.entities.project_command import CommandName, ProjectCommandSet
from app.domain.exceptions import DomainValidationError


class Capability(StrEnum):
    READ = "read"
    CREATE_WORKSPACE = "create_workspace"
    MODIFY_CODE = "modify_code"
    RUN_TESTS = "run_tests"
    OPEN_PULL_REQUEST = "open_pull_request"


@dataclass(frozen=True, slots=True)
class ProjectCapabilities:
    declared: frozenset[Capability]

    def has(self, capability: Capability) -> bool:
        return capability in self.declared

    def validate_against(
        self,
        *,
        has_local_path: bool,
        has_workspace_path: bool,
        has_repository: bool,
        production_access: bool,
        commands: ProjectCommandSet,
        project_key: str,
    ) -> None:
        """Comprueba que cada capacidad declarada tiene su prerrequisito."""
        requisitos: dict[Capability, tuple[bool, str]] = {
            Capability.READ: (has_local_path, "no hay local_path configurada"),
            Capability.CREATE_WORKSPACE: (
                has_workspace_path,
                "no hay workspace_path configurada",
            ),
            Capability.MODIFY_CODE: (
                has_local_path and not production_access,
                "requiere local_path y production_access=false",
            ),
            Capability.RUN_TESTS: (
                commands.has(CommandName.TEST),
                "el proyecto no declara un comando 'test'",
            ),
            Capability.OPEN_PULL_REQUEST: (
                has_repository,
                "no hay repositorio Git configurado",
            ),
        }

        for capability in self.declared:
            cumple, motivo = requisitos[capability]
            if not cumple:
                raise DomainValidationError(
                    f"El proyecto '{project_key}' declara la capacidad "
                    f"'{capability}' pero {motivo}."
                )
