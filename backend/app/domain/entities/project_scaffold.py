"""Entidades de la creación de proyectos nuevos desde cero (scaffold).

Distinto de `project_metadata.py`: aquello describe un proyecto YA integrado en
`config/projects.yaml` (la única fuente de verdad del catálogo operable por
pipelines y agentes, ADR 0006). Esto describe la SOLICITUD de arrancar uno
nuevo y su registro, que vive en su propio almacén (ver
`ports/project_creation_registry.py`) hasta que un administrador lo incorpore
al catálogo versionado mediante el flujo de revisión habitual de la fábrica.

Ningún campo de aquí lleva credenciales: el repositorio remoto se referencia
por su URL pública, nunca por un remoto autenticado ni un token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_command import CommandName, ProjectCommandSet
from app.domain.exceptions import DomainValidationError

#: Minúsculas, dígitos y guiones simples, empezando por una letra. El mismo
#: slug se usa como directorio de scaffold y como nombre del repositorio
#: remoto, así que las reglas son las más estrictas de los dos mundos.
SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
MIN_SLUG_LENGTH = 3
MAX_SLUG_LENGTH = 40
MAX_NAME_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 500


class StackTemplate(StrEnum):
    FASTAPI_NEXTJS = "fastapi-nextjs"
    FASTAPI_ONLY = "fastapi-only"
    NEXTJS_ONLY = "nextjs-only"

    @property
    def has_backend(self) -> bool:
        return self is not StackTemplate.NEXTJS_ONLY

    @property
    def has_frontend(self) -> bool:
        return self is not StackTemplate.FASTAPI_ONLY


class RepoVisibility(StrEnum):
    PRIVATE = "private"
    PUBLIC = "public"


@dataclass(frozen=True, slots=True)
class NewProjectRequest:
    """Lo que pide una persona al crear un proyecto. Ya validado.

    `python_version`/`node_version` solo se exigen para la mitad del stack que
    los necesita: una plantilla `nextjs-only` no tiene por qué declarar una
    versión de Python que nunca va a usar.

    `capabilities` y `commands` son las mismas nociones que
    `ProjectCapabilities`/`ProjectCommandSet` del catálogo (`project_metadata.py`):
    quien crea el proyecto decide, desde el primer momento, qué comandos declara
    y qué puede hacer un agente sobre él. `open_pull_request` no se valida aquí
    porque depende de si el repositorio remoto llega a crearse, algo que se sabe
    más tarde, en el caso de uso.
    """

    slug: str
    name: str
    description: str
    stack: StackTemplate
    python_version: str
    node_version: str
    repo_visibility: RepoVisibility
    capabilities: frozenset[Capability] = frozenset()
    commands: ProjectCommandSet = field(default_factory=ProjectCommandSet)

    def __post_init__(self) -> None:
        if not SLUG_PATTERN.match(self.slug):
            raise DomainValidationError(
                "El identificador del proyecto debe ser minúsculas, dígitos y "
                "guiones, y empezar por una letra."
            )
        if not (MIN_SLUG_LENGTH <= len(self.slug) <= MAX_SLUG_LENGTH):
            raise DomainValidationError(
                f"El identificador del proyecto debe tener entre {MIN_SLUG_LENGTH} "
                f"y {MAX_SLUG_LENGTH} caracteres."
            )
        if not self.name.strip():
            raise DomainValidationError("El proyecto necesita un nombre.")
        if len(self.name) > MAX_NAME_LENGTH:
            raise DomainValidationError(f"El nombre no puede superar {MAX_NAME_LENGTH} caracteres.")
        if len(self.description) > MAX_DESCRIPTION_LENGTH:
            raise DomainValidationError(
                f"La descripción no puede superar {MAX_DESCRIPTION_LENGTH} caracteres."
            )
        if self.stack.has_backend and not self.python_version.strip():
            raise DomainValidationError("El stack elegido necesita una versión de Python.")
        if self.stack.has_frontend and not self.node_version.strip():
            raise DomainValidationError("El stack elegido necesita una versión de Node.")
        if Capability.RUN_TESTS in self.capabilities and not self.commands.has(CommandName.TEST):
            raise DomainValidationError(
                "La capacidad 'run_tests' exige declarar el comando 'test'."
            )


class ProjectCreationStatus(StrEnum):
    """Desenlace de una creación.

    `SCAFFOLDED` es el caso normal cuando el repositorio remoto no se pudo
    crear (o no había credenciales del cofre para hacerlo): el código local
    existe igualmente y queda como aviso, nunca como fallo duro — crear el
    scaffold no depende de tener ya un remoto.
    """

    SCAFFOLDED = "scaffolded"
    REPOSITORY_CREATED = "repository_created"


@dataclass(frozen=True, slots=True)
class ScaffoldedProject:
    """Registro persistido de un proyecto creado desde la fábrica.

    `scaffold_path` es una ruta de la máquina: mismo criterio que
    `local_path`/`workspace_path` en `ProjectMetadata`, no se expone en
    respuestas de la API. `repository_url` es la URL pública/https del
    repositorio (segura de mostrar) — nunca un remoto autenticado.
    """

    creation_id: str
    slug: str
    name: str
    description: str
    stack: StackTemplate
    python_version: str
    node_version: str
    repo_visibility: RepoVisibility
    repository_url: str | None
    scaffold_path: str
    status: ProjectCreationStatus
    created_at: datetime
    created_by: str
    capabilities: frozenset[Capability] = frozenset()
    commands: ProjectCommandSet = field(default_factory=ProjectCommandSet)
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.creation_id.strip():
            raise DomainValidationError("El registro de creación necesita un identificador.")
        if not self.scaffold_path.strip():
            raise DomainValidationError("El registro de creación necesita la ruta del scaffold.")
        if not self.created_by.strip():
            raise DomainValidationError("El registro de creación necesita quién lo pidió.")
        if (self.status is ProjectCreationStatus.REPOSITORY_CREATED) != (
            self.repository_url is not None
        ):
            raise DomainValidationError(
                "El estado 'repository_created' debe llevar la URL del repositorio, y "
                "solo ese estado la lleva."
            )
