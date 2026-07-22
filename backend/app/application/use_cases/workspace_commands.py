"""Casos de uso que **escriben**: crear y eliminar workspaces.

Son los primeros de la plataforma que modifican algo. Por eso el orden de las
comprobaciones importa: todo lo que puede rechazarse se rechaza **antes** de
tocar el disco, y el repositorio principal se exige limpio.

Lo que Git escribe al crear un workspace se limita a `refs/heads/<rama>` y a
`.git/worktrees/`. Ni `main`, ni el árbol de trabajo principal, ni el índice.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.application.use_cases.project_queries import GetProject
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.workspace import (
    Workspace,
    WorkspaceId,
    WorkspaceRecord,
    WorktreeEntry,
)
from app.domain.exceptions import DomainValidationError
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.domain.services import workspace_rules

logger = get_logger(__name__)

WORKSPACE_NOT_FOUND = "No existe el workspace solicitado."

SOURCE_DIRTY = "El repositorio de origen tiene cambios sin confirmar: no se crea ningún workspace."

# Cuántas rutas bloqueantes se nombran en el error. Son rutas relativas al
# repositorio, tal y como las da `git status --porcelain`: nunca absolutas.
MAX_DIRTY_PATHS_SHOWN = 3


def _dirty_source_message(bloqueantes: tuple[str, ...]) -> str:
    if not bloqueantes:
        return SOURCE_DIRTY
    muestra = ", ".join(bloqueantes[:MAX_DIRTY_PATHS_SHOWN])
    resto = len(bloqueantes) - MAX_DIRTY_PATHS_SHOWN
    cola = f" y {resto} más" if resto > 0 else ""
    return f"{SOURCE_DIRTY} Ficheros: {muestra}{cola}."


class CreateWorkspace:
    def __init__(
        self,
        catalog: ProjectCatalog,
        git: WorkspaceGit,
        registry: WorkspaceRegistry,
    ) -> None:
        self._get_project = GetProject(catalog)
        self._git = git
        self._registry = registry

    def execute(self, project_key: str, branch: str, created_by: str) -> Workspace:
        project = self._get_project.execute(project_key)

        if not project.capabilities.has(Capability.CREATE_WORKSPACE):
            raise DomainValidationError(
                f"El proyecto '{project.key.value}' no declara la capacidad 'create_workspace'."
            )

        # AiBranch valida prefijo y forma; lanza DomainValidationError (422).
        rama = AiBranch(branch)

        if rama.value == project.default_branch:
            raise DomainValidationError("No se puede crear un workspace sobre la rama principal.")

        workspace_id = workspace_rules.build_workspace_id(project.key, rama)
        destino = workspace_rules.workspace_directory(project.workspace_path, workspace_id)

        # Cinturón y tirantes: el identificador ya no puede expresar travesía,
        # pero la ruta se verifica contenida de todas formas.
        if not workspace_rules.is_within(destino, project.workspace_path):
            raise ConflictError("La ruta calculada del workspace queda fuera del área permitida.")

        if self._registry.get(workspace_id) is not None:
            raise ConflictError("Ya existe un workspace registrado para esa rama.")

        if not self._git.path_is_free(destino):
            raise ConflictError("La ruta del workspace ya está ocupada.")

        if self._git.branch_exists(project.local_path, rama.value):
            raise ConflictError(f"La rama '{rama.value}' ya existe en el repositorio.")

        if not self._git.branch_exists(project.local_path, project.default_branch):
            raise DomainValidationError(
                f"La rama base '{project.default_branch}' no existe localmente. "
                "No se consulta la red para obtenerla."
            )

        estado_origen = self._git.working_tree_state(project.local_path)
        if estado_origen is None:
            raise ConflictError("No se ha podido determinar el estado del repositorio de origen.")
        if not estado_origen.is_clean:
            # La única deriva tolerada es la de los agent.yaml que reescribe la
            # interfaz de equipo (ADR 0018): el worktree nace del estado
            # confirmado y no la arrastra. Un árbol sucio sin rutas enumeradas
            # es estado desconocido y bloquea igual que siempre.
            bloqueantes = workspace_rules.blocking_dirty_paths(estado_origen.dirty_paths)
            if bloqueantes or not estado_origen.dirty_paths:
                raise ConflictError(_dirty_source_message(bloqueantes))
            logger.info(
                "deriva_de_equipo_tolerada",
                project=project.key.value,
                paths=list(estado_origen.dirty_paths),
            )

        self._git.add_worktree(
            repository=project.local_path,
            path=destino,
            branch=rama.value,
            base=project.default_branch,
        )

        record = WorkspaceRecord(
            workspace_id=workspace_id,
            project_key=project.key,
            branch=rama,
            base_branch=project.default_branch,
            path=destino,
            created_at=datetime.now(UTC),
            created_by=created_by,
        )

        try:
            self._registry.save(record)
        except Exception:
            # Un worktree sin registro sería un huérfano no gestionable: se
            # deshace lo recién creado, que por construcción está limpio.
            logger.error("registro_de_workspace_fallido", workspace_id=workspace_id.value)
            self._git.remove_worktree(project.local_path, destino)
            raise

        logger.info(
            "workspace_creado",
            workspace_id=workspace_id.value,
            project=project.key.value,
            branch=rama.value,
            created_by=created_by,
        )

        return Workspace(
            record=record,
            exists=True,
            state=self._git.working_tree_state(destino),
        )


class RemoveWorkspace:
    """Eliminación de un workspace gestionado.

    Ocho comprobaciones antes de borrar nada, y el borrado lo hace
    `git worktree remove` sin `--force`. Aquí no hay `rm -rf`, ni
    `shutil.rmtree`, ni `git branch -D`: **la rama se conserva**.
    """

    def __init__(
        self,
        catalog: ProjectCatalog,
        git: WorkspaceGit,
        registry: WorkspaceRegistry,
    ) -> None:
        self._catalog = catalog
        self._git = git
        self._registry = registry

    def execute(self, workspace_id: str) -> None:
        try:
            identificador = WorkspaceId(workspace_id)
        except DomainValidationError as exc:
            raise NotFoundError(WORKSPACE_NOT_FOUND) from exc

        # 1. Sin registro no hay workspace gestionado, y lo no gestionado no se toca.
        record = self._registry.get(identificador)
        if record is None:
            raise NotFoundError(WORKSPACE_NOT_FOUND)

        project = self._catalog.get(record.project_key)
        if project is None:
            raise ConflictError("El proyecto del workspace ya no está en el catálogo.")

        # 2. La ruta debe seguir dentro del área de workspaces del proyecto.
        if not workspace_rules.is_within(record.path, project.workspace_path):
            raise ConflictError("El workspace apunta fuera del área permitida; no se elimina.")

        # 3. Debe seguir siendo un worktree registrado en ESE repositorio.
        entrada = self._find_worktree(project, record)
        if entrada is None:
            raise ConflictError(
                "El workspace no figura como worktree del repositorio; no se elimina. "
                "Puede tratarse de un registro huérfano."
            )

        # 4. Jamás el worktree principal.
        if entrada.is_main:
            raise ConflictError("No se elimina el worktree principal del repositorio.")

        # 5. Solo ramas ai/*, y nunca la rama principal.
        if not workspace_rules.is_ai_branch(entrada.branch):
            raise ConflictError("El workspace no está en una rama 'ai/'; no se elimina.")
        if entrada.branch == project.default_branch:
            raise ConflictError("No se elimina un workspace situado en la rama principal.")

        # 6. Sin cambios, y sin ficheros sin seguimiento.
        estado = self._git.working_tree_state(record.path)
        if estado is None:
            raise ConflictError("No se ha podido determinar el estado del workspace.")
        # Los ficheros sin seguimiento se comprueban primero: también hacen que
        # `is_clean` sea falso, y el mensaje genérico ocultaría la causa real.
        if estado.has_untracked:
            raise ConflictError(
                "El workspace contiene ficheros sin seguimiento. El descarte "
                "explícito no está disponible en esta versión."
            )
        if not estado.is_clean:
            raise ConflictError(
                "El workspace tiene cambios sin confirmar. El descarte explícito "
                "no está disponible en esta versión."
            )

        # 7. Borra git, no nosotros. Sin --force: si algo cambió entre la
        #    comprobación y ahora, git se niega.
        self._git.remove_worktree(project.local_path, record.path)

        # 8. El registro se retira al final. La rama se conserva a propósito.
        self._registry.delete(identificador)

        logger.info(
            "workspace_eliminado",
            workspace_id=identificador.value,
            project=project.key.value,
            branch=record.branch.value,
            branch_preserved=True,
        )

    def _find_worktree(
        self, project: ProjectMetadata, record: WorkspaceRecord
    ) -> WorktreeEntry | None:
        objetivo = workspace_rules.resolve(record.path)
        for entrada in self._git.list_worktrees(project.local_path):
            if workspace_rules.resolve(entrada.path) == objetivo:
                return entrada
        return None
