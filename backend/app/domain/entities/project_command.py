"""Comandos declarados de un proyecto.

Se guardan como **listas de argumentos**, nunca como cadenas de shell: sin shell
no hay nada que inyectar. Aun así cada token se valida (ver
`domain/services/command_policy.py`), porque el catálogo es editable a mano.

En este hito los comandos son DATOS. Nada los ejecuta.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath

from app.domain.exceptions import DomainValidationError


class CommandName(StrEnum):
    TEST = "test"
    LINT = "lint"
    TYPECHECK = "typecheck"
    BUILD = "build"
    COMPOSE_CONFIG = "compose_config"
    PREPARE_BACKEND = "prepare_backend"
    PREPARE_FRONTEND = "prepare_frontend"


@dataclass(frozen=True, slots=True)
class ProjectCommand:
    name: CommandName
    argv: tuple[str, ...]
    workdir: str = "."

    def __post_init__(self) -> None:
        if not self.argv:
            raise DomainValidationError(f"El comando '{self.name}' no tiene argumentos.")
        if not all(token.strip() for token in self.argv):
            raise DomainValidationError(f"El comando '{self.name}' tiene argumentos vacíos.")

        workdir = PurePosixPath(self.workdir)
        if workdir.is_absolute():
            raise DomainValidationError(
                f"El workdir de '{self.name}' debe ser relativo al proyecto."
            )
        if ".." in workdir.parts:
            raise DomainValidationError(
                f"El workdir de '{self.name}' no puede salir del proyecto con '..'."
            )


@dataclass(frozen=True, slots=True)
class ProjectCommandSet:
    commands: tuple[ProjectCommand, ...] = ()

    def __post_init__(self) -> None:
        nombres = [command.name for command in self.commands]
        if len(set(nombres)) != len(nombres):
            raise DomainValidationError("Hay comandos duplicados en el proyecto.")

    def get(self, name: CommandName) -> ProjectCommand | None:
        return next((command for command in self.commands if command.name is name), None)

    def has(self, name: CommandName) -> bool:
        return self.get(name) is not None

    @property
    def names(self) -> tuple[CommandName, ...]:
        return tuple(command.name for command in self.commands)
