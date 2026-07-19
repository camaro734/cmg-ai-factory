"""Caso de uso del Command Runner: ejecutar un comando del catálogo.

Es el primer punto de la plataforma que **ejecuta código de un proyecto**. Todo
lo demás de este módulo existe para acotar exactamente qué código, dónde y con
qué (ADR 0009).

Doce comprobaciones antes de lanzar nada, y ninguna de ellas confía en el
cliente. En particular:

- El **comando** no lo elige quien llama: elige un nombre de un conjunto cerrado,
  y el `argv` sale del catálogo. Nunca se acepta una cadena, ni argumentos
  extra, ni un comando libre.
- La **ruta** no llega nunca desde fuera: se resuelve
  `execution_id → ejecución → workspace_id → workspace gestionado`.
- El **repositorio principal** está descartado por cinco vías distintas, no por
  una. Esas cinco viven en `domain/services/command_target.py`, porque esta capa
  no toca rutas.

Lo que sigue estando fuera de alcance, sin excepción: Claude Code, cualquier LLM,
modificar ficheros por cuenta de un agente, commit, push, Pull Requests, GitHub,
ejecución paralela, colas y reintentos automáticos.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.entities.command_run import CommandRunRecord, CommandRunStatus
from app.domain.entities.execution import ExecutionId, ExecutionRecord, ExecutionStatus
from app.domain.entities.project_command import CommandName, ProjectCommand
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.workspace import WorkspaceRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.command_executor import CommandExecutor, CommandInvocation
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError
from app.domain.ports.command_run_registry import (
    CommandRunAlreadyExistsError,
    CommandRunRegistry,
)
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.domain.services import (
    command_policy,
    command_run_rules,
    command_target,
    output_safety,
)

logger = get_logger(__name__)

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."
COMMAND_NOT_FOUND = "El proyecto no declara ese comando en su catálogo."

NOT_PREPARED_MESSAGE = (
    "La ejecución no está en estado 'prepared': no hay un workspace donde "
    "ejecutar nada. Prepárala primero."
)

UNMANAGED_WORKSPACE_MESSAGE = (
    "El workspace de la ejecución no figura en el registro de la fábrica. No se "
    "ejecuta nada en un workspace no gestionado."
)

NOT_A_WORKTREE_MESSAGE = "El workspace no figura como worktree del repositorio; no se ejecuta nada."

DUPLICATE_MESSAGE = (
    "Ya existe una ejecución de comando para ese run_request_id. Un resultado "
    "anterior no se sobrescribe: para volver a lanzar el comando, usa un "
    "run_request_id nuevo."
)

LOCKED_MESSAGE = (
    "Ya hay un comando en curso para esa ejecución. No se lanza otro proceso ni "
    "se toca el bloqueo existente. Si crees que quedó colgado de una ejecución "
    "anterior, revísalo: en esta versión no se libera automáticamente."
)


class RunCommand:
    def __init__(
        self,
        catalog: ProjectCatalog,
        executions: ExecutionRegistry,
        workspaces: WorkspaceRegistry,
        git: WorkspaceGit,
        runs: CommandRunRegistry,
        executor: CommandExecutor,
        lock: CommandLock,
    ) -> None:
        self._catalog = catalog
        self._executions = executions
        self._workspaces = workspaces
        self._git = git
        self._runs = runs
        self._executor = executor
        self._lock = lock

    def execute(
        self,
        execution_id: str,
        command_name: str,
        run_request_id: str,
        requested_by: str,
    ) -> CommandRunRecord:
        # 1. El nombre debe pertenecer al conjunto cerrado de comandos. Aquí se
        #    cierra la puerta a cualquier comando libre: lo que no es un
        #    CommandName no llega ni a mirarse contra el catálogo.
        nombre = _parse_command_name(command_name)

        # 2. La ejecución debe existir y estar preparada.
        ejecucion = self._load_execution(execution_id)
        if ejecucion.status is not ExecutionStatus.PREPARED:
            raise ConflictError(NOT_PREPARED_MESSAGE)

        # 3. Una ejecución preparada tiene workspace por invariante, pero el
        #    registro se lee de disco y podría venir de otra versión.
        if ejecucion.workspace_id is None:
            raise ConflictError(NOT_PREPARED_MESSAGE)

        workspace = self._workspaces.get(ejecucion.workspace_id)
        if workspace is None:
            raise ConflictError(UNMANAGED_WORKSPACE_MESSAGE)

        # 4. El proyecto sale del registro de la ejecución, nunca del cliente.
        proyecto = self._catalog.get(ejecucion.project_key)
        if proyecto is None:
            raise ConflictError("El proyecto de la ejecución ya no está en el catálogo.")

        # 5. El comando debe estar declarado en ESE proyecto.
        comando = proyecto.commands.get(nombre)
        if comando is None:
            raise NotFoundError(COMMAND_NOT_FOUND)

        # 6. Bloqueados por decisión explícita, aunque estén declarados.
        if command_run_rules.is_blocked(nombre):
            raise ConflictError(command_run_rules.BLOCKED_COMMAND_MESSAGE)

        # 7. La capacidad que el comando exija debe estar declarada.
        capacidad = command_run_rules.required_capability(nombre)
        if capacidad is not None and not proyecto.capabilities.has(capacidad):
            raise DomainValidationError(
                f"El proyecto '{proyecto.key.value}' no declara la capacidad "
                f"'{capacidad.value}', necesaria para ejecutar '{nombre.value}'."
            )

        # 8. La política se vuelve a aplicar aquí, aunque el catálogo ya la
        #    aplicó al cargarse. Es barata, y el catálogo se edita a mano: lo que
        #    protege es que este punto no dependa de cuándo se validó.
        command_policy.validate_command(comando)

        # 9-11. Dónde se ejecuta. Las comprobaciones de ruta y rama viven en el
        #       dominio; aquí solo se le da lo que necesita.
        invocacion = self._build_invocation(proyecto, workspace, ejecucion, comando)

        # 12. Un comando por ejecución. El bloqueo se toma antes de crear el
        #     registro y se libera pase lo que pase.
        try:
            with self._lock.hold(ejecucion.execution_id.value):
                return self._run(
                    ejecucion=ejecucion,
                    workspace=workspace,
                    proyecto=proyecto,
                    comando=comando,
                    invocacion=invocacion,
                    run_request_id=run_request_id,
                    requested_by=requested_by,
                )
        except LockNotAvailableError as exc:
            raise ConflictError(LOCKED_MESSAGE) from exc

    # --- Interno ------------------------------------------------------------

    def _load_execution(self, execution_id: str) -> ExecutionRecord:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso
            # para quien llama: no existe.
            raise NotFoundError(EXECUTION_NOT_FOUND) from exc

        record = self._executions.get(identificador)
        if record is None:
            raise NotFoundError(EXECUTION_NOT_FOUND)
        return record

    def _build_invocation(
        self,
        proyecto: ProjectMetadata,
        workspace: WorkspaceRecord,
        ejecucion: ExecutionRecord,
        comando: ProjectCommand,
    ) -> CommandInvocation:
        """Traduce el rechazo del dominio a un 409, con su mensaje intacto.

        Los mensajes de `CommandTargetError` los escribimos nosotros y no
        contienen rutas, así que se pueden mostrar tal cual.
        """
        entrada = command_target.find_worktree(
            self._git.list_worktrees(proyecto.local_path), workspace.path
        )
        if entrada is None:
            raise ConflictError(NOT_A_WORKTREE_MESSAGE)

        try:
            return command_target.build_invocation(
                command=comando,
                timeout_seconds=command_run_rules.timeout_for(comando.name),
                workspace_path=workspace.path,
                project_local_path=proyecto.local_path,
                project_workspace_path=proyecto.workspace_path,
                worktree=entrada,
                execution_branch=ejecucion.branch.value,
                default_branch=proyecto.default_branch,
            )
        except command_target.CommandTargetError as exc:
            raise ConflictError(str(exc)) from exc

    def _run(
        self,
        *,
        ejecucion: ExecutionRecord,
        workspace: WorkspaceRecord,
        proyecto: ProjectMetadata,
        comando: ProjectCommand,
        invocacion: CommandInvocation,
        run_request_id: str,
        requested_by: str,
    ) -> CommandRunRecord:
        run_id = command_run_rules.build_command_run_id(run_request_id, comando.name)

        if self._runs.get(run_id) is not None:
            # Comprobación temprana para dar un 409 claro. La garantía real la da
            # `save_new`, que es atómica: esto solo evita trabajo inútil.
            raise ConflictError(DUPLICATE_MESSAGE)

        record = CommandRunRecord(
            run_id=run_id,
            run_request_id=run_request_id,
            execution_id=ejecucion.execution_id.value,
            # Del registro del workspace, que es quien manda sobre su identidad.
            workspace_id=workspace.workspace_id,
            project_key=proyecto.key,
            command_name=comando.name,
            status=CommandRunStatus.RUNNING,
            timeout_seconds=invocacion.timeout_seconds,
            started_at=datetime.now(UTC),
            requested_by=requested_by,
        )

        # El estado se persiste ANTES de lanzar nada: si el proceso del servidor
        # cae a mitad, queda el rastro en 'running' y se ve al consultar.
        try:
            self._runs.save_new(record)
        except CommandRunAlreadyExistsError as exc:
            raise ConflictError(DUPLICATE_MESSAGE) from exc

        logger.info(
            "comando_iniciado",
            run_id=run_id.value,
            execution_id=record.execution_id,
            workspace_id=record.workspace_id.value,
            project=proyecto.key.value,
            command=comando.name.value,
            timeout_seconds=record.timeout_seconds,
            requested_by=requested_by,
        )

        resultado = self._executor.run(invocacion)

        terminado = replace(
            record,
            status=command_run_rules.status_for(resultado.exit_code, resultado.timed_out),
            finished_at=datetime.now(UTC),
            exit_code=resultado.exit_code,
            duration_ms=resultado.duration_ms,
            # Único camino de la salida de un proceso a un registro o a una
            # respuesta HTTP: aquí se redacta y se recorta.
            output=output_safety.safe_output(
                resultado.stdout,
                resultado.stderr,
                known_paths=command_target.known_paths(
                    workspace_path=workspace.path,
                    project_local_path=proyecto.local_path,
                    project_workspace_path=proyecto.workspace_path,
                ),
            ),
        )
        self._runs.update(terminado)

        logger.info(
            "comando_terminado",
            run_id=run_id.value,
            command=comando.name.value,
            status=terminado.status.value,
            exit_code=terminado.exit_code,
            duration_ms=terminado.duration_ms,
        )
        return terminado


def _parse_command_name(command_name: str) -> CommandName:
    try:
        return CommandName(command_name)
    except ValueError as exc:
        # No se dice qué comandos existen: eso es `GET /projects/{key}/commands`,
        # que exige permiso de admin.
        raise NotFoundError(COMMAND_NOT_FOUND) from exc
