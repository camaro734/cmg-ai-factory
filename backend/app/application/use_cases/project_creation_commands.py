"""Caso de uso de creación de un proyecto nuevo desde cero.

Orquesta, en este orden:

1. Comprobar que el slug no está ya usado por un proyecto creado antes.
2. Crear el repositorio remoto VACÍO (sin push) a través del puerto de forja,
   leyendo la credencial de la sesión que un administrador preparó en el
   servidor (el mismo `gh` de la Entrega, ADR 0011) — nunca creándola,
   modificándola ni borrándola desde aquí.
3. Generar el scaffold en disco, con `factory.config.yaml` referenciando la URL
   pública del repositorio si se creó.
4. Persistir el registro de la creación.

Si el paso 2 falla (forja no disponible, nombre ya tomado en la organización,
etc.), la creación NO se aborta: el scaffold se genera igual y el desenlace
queda como `scaffolded` con un aviso, nunca como un 500. El scaffold local
nunca depende de que el remoto exista.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.core.exceptions import NotImplementedAdapterError
from app.core.logging import get_logger
from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_scaffold import (
    NewProjectRequest,
    ProjectCreationStatus,
    ScaffoldedProject,
)
from app.domain.exceptions import DomainValidationError
from app.domain.ports.git_provider import GitProvider
from app.domain.ports.git_publisher import GitPublishError
from app.domain.ports.project_creation_registry import ProjectCreationRegistry
from app.domain.ports.project_scaffolder import ProjectScaffolder
from app.domain.services.command_policy import validate_command

logger = get_logger(__name__)

SLUG_TAKEN_MESSAGE = "Ya existe un proyecto creado desde la fábrica con ese identificador."


class CreateProject:
    def __init__(
        self,
        scaffolder: ProjectScaffolder,
        provider: GitProvider,
        registry: ProjectCreationRegistry,
        *,
        repo_owner: str,
    ) -> None:
        self._scaffolder = scaffolder
        self._provider = provider
        self._registry = registry
        self._repo_owner = repo_owner

    async def execute(self, request: NewProjectRequest, *, requested_by: str) -> ScaffoldedProject:
        if self._registry.slug_exists(request.slug):
            raise DomainValidationError(SLUG_TAKEN_MESSAGE)

        for command in request.commands.commands:
            validate_command(command)

        warnings: list[str] = []
        repository_url: str | None = None

        try:
            remote = await self._provider.create_repository(
                self._repo_owner,
                request.slug,
                private=request.repo_visibility.value == "private",
                description=request.description,
            )
            repository_url = remote.url
        except GitPublishError as exc:
            logger.warning(
                "creacion_proyecto_repositorio_fallido", slug=request.slug, error=str(exc)
            )
            warnings.append(f"No se ha podido crear el repositorio remoto: {exc}")
        except NotImplementedAdapterError:
            # Sin cofre configurado para la forja (ADR 0011: mismo `gh` que la
            # Entrega), el proveedor es el STUB. Mismo desenlace que un fallo de
            # la forja: el scaffold local no depende de que el remoto exista.
            logger.warning("creacion_proyecto_forja_no_configurada", slug=request.slug)
            warnings.append(
                "No hay sesión de GitHub configurada: no se ha creado el repositorio remoto."
            )

        scaffold_path = self._scaffolder.generate(request, repository_url=repository_url)

        status = (
            ProjectCreationStatus.REPOSITORY_CREATED
            if repository_url is not None
            else ProjectCreationStatus.SCAFFOLDED
        )

        capabilities = set(request.capabilities)
        if Capability.OPEN_PULL_REQUEST in capabilities and repository_url is None:
            capabilities.discard(Capability.OPEN_PULL_REQUEST)
            warnings.append(
                "No se declara la capacidad 'open_pull_request': no se ha creado "
                "repositorio remoto."
            )

        project = ScaffoldedProject(
            creation_id=str(uuid.uuid4()),
            slug=request.slug,
            name=request.name,
            description=request.description,
            stack=request.stack,
            python_version=request.python_version,
            node_version=request.node_version,
            repo_visibility=request.repo_visibility,
            repository_url=repository_url,
            scaffold_path=str(scaffold_path),
            status=status,
            created_at=datetime.now(UTC),
            created_by=requested_by,
            capabilities=frozenset(capabilities),
            commands=request.commands,
            warnings=tuple(warnings),
        )
        self._registry.save(project)
        logger.info(
            "proyecto_creado",
            slug=request.slug,
            status=status.value,
            has_repository=repository_url is not None,
            requested_by=requested_by,
        )
        return project


class ListProjectCreations:
    def __init__(self, registry: ProjectCreationRegistry) -> None:
        self._registry = registry

    def execute(self) -> tuple[ScaffoldedProject, ...]:
        return self._registry.list_all()
