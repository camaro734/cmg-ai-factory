"""Caso de uso del Claude Code Adapter: poner a Claude a trabajar.

Es el primer punto de la plataforma que **modifica ficheros por cuenta de una
IA**. Todo lo demás de este módulo existe para acotar qué agente, dónde, con qué
instrucciones y durante cuánto tiempo (ADR 0010).

Catorce comprobaciones antes de lanzar nada, y ninguna confía en el cliente:

- La **ruta** no llega nunca desde fuera: se resuelve
  `execution_id → ejecución → workspace_id → workspace gestionado`.
- El **repositorio principal** está descartado por las mismas cinco vías del
  ADR 0009, reutilizadas sin reimplementarlas.
- El **`argv`** sale de constantes del dominio; el **modelo**, del catálogo.
- La **descripción** se acepta, pero se comprueba contra el digest que la
  ejecución guardó al crearse y contra la huella del plan. Una descripción que no
  sea la que originó la ejecución no llega a construir ningún prompt.

Lo que sigue estando fuera de alcance, sin excepción: commits, push, Pull
Requests, GitHub, `Bash` dentro de Claude, ejecutar pruebas, varios agentes en
paralelo, otros proveedores y producción.
"""

from __future__ import annotations

import hmac
from dataclasses import replace
from datetime import UTC, datetime

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.entities.agent_run import AgentRunRecord, AgentRunStatus
from app.domain.entities.execution import ExecutionId, ExecutionRecord, ExecutionStatus
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.work_request import WorkRequest
from app.domain.entities.workspace import WorkspaceRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_executor import AgentExecutor, AgentInvocation
from app.domain.ports.agent_run_registry import (
    AgentRunAlreadyExistsError,
    AgentRunRegistry,
)
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.workspace_change_inspector import WorkspaceChangeInspector
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.domain.services import (
    agent_prompt,
    agent_run_rules,
    agent_target,
    command_target,
    execution_rules,
    output_safety,
)

logger = get_logger(__name__)

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."

#: Clave del bloqueo global. Fija y distinta de cualquier `execution_id`, que
#: siempre empieza por `exec--`: no puede colisionar con uno.
GLOBAL_LOCK_KEY = "agent--global"

NOT_PREPARED_MESSAGE = (
    "La ejecución no está en estado 'prepared': no hay un workspace donde "
    "trabajar. Prepárala primero."
)

UNMANAGED_WORKSPACE_MESSAGE = (
    "El workspace de la ejecución no figura en el registro de la fábrica. No se "
    "lanza ningún agente en un workspace no gestionado."
)

NOT_A_WORKTREE_MESSAGE = (
    "El workspace no figura como worktree del repositorio; no se lanza ningún agente."
)

MISMATCH_MESSAGE = (
    "La descripción o la huella del plan no coinciden con las de la ejecución. "
    "No se ha lanzado ningún agente ni se ha creado ningún registro. Comprueba "
    "que ejecutas la misma tarea que se registró."
)

DUPLICATE_MESSAGE = (
    "Ya existe una ejecución de agente para ese agent_run_request_id. Un "
    "resultado anterior no se sobrescribe: para volver a lanzar el agente, usa "
    "un agent_run_request_id nuevo."
)

LOCKED_MESSAGE = (
    "Ya hay un comando o un agente en curso para esa ejecución. No se lanza "
    "nada ni se toca el bloqueo existente. Si crees que quedó colgado de una "
    "ejecución anterior, revísalo: en esta versión no se libera automáticamente."
)

GLOBAL_LOCKED_MESSAGE = (
    "Ya hay un agente en curso en la fábrica. En esta versión solo puede haber "
    "uno a la vez: espera a que termine."
)

NO_MODEL_MESSAGE = (
    "El catálogo no declara un modelo de Anthropic para el rol de esta "
    "ejecución. No se lanza ningún agente."
)

CHANGES_UNKNOWN_WARNING = (
    "No se ha podido determinar qué cambió el agente en el workspace. Revísalo a "
    "mano antes de continuar."
)


class RunClaudeAgent:
    def __init__(
        self,
        catalog: ProjectCatalog,
        executions: ExecutionRegistry,
        workspaces: WorkspaceRegistry,
        git: WorkspaceGit,
        runs: AgentRunRegistry,
        executor: AgentExecutor,
        lock: CommandLock,
        planner: PlanWorkRequest,
        changes: WorkspaceChangeInspector,
        # Cadena, no Path: esta capa no puede importar `pathlib` (hay un test
        # estructural que lo comprueba). Que sea absoluta ya se validó al arrancar.
        binary_path: str,
        timeout_seconds: int,
        max_budget_usd: float,
    ) -> None:
        self._catalog = catalog
        self._executions = executions
        self._workspaces = workspaces
        self._git = git
        self._runs = runs
        self._executor = executor
        self._lock = lock
        self._planner = planner
        self._changes = changes
        self._binary_path = binary_path
        self._timeout_seconds = timeout_seconds
        self._max_budget_usd = max_budget_usd

    def execute(
        self,
        execution_id: str,
        agent_run_request_id: str,
        description: str,
        project_hint: ProjectKey | None,
        plan_fingerprint: str,
        requested_by: str,
    ) -> AgentRunRecord:
        # 1. La ejecución debe existir y estar preparada.
        ejecucion = self._load_execution(execution_id)
        if ejecucion.status is not ExecutionStatus.PREPARED:
            raise ConflictError(NOT_PREPARED_MESSAGE)

        # 2. Una ejecución preparada tiene workspace por invariante, pero el
        #    registro se lee de disco y podría venir de otra versión.
        if ejecucion.workspace_id is None:
            raise ConflictError(NOT_PREPARED_MESSAGE)

        workspace = self._workspaces.get(ejecucion.workspace_id)
        if workspace is None:
            raise ConflictError(UNMANAGED_WORKSPACE_MESSAGE)

        # 3. El proyecto sale del registro de la ejecución, nunca del cliente.
        proyecto = self._catalog.get(ejecucion.project_key)
        if proyecto is None:
            raise ConflictError("El proyecto de la ejecución ya no está en el catálogo.")

        # 4. Modificar ficheros por cuenta de un agente es exactamente lo que
        #    significa `modify_code`.
        if not proyecto.capabilities.has(agent_run_rules.REQUIRED_CAPABILITY):
            raise DomainValidationError(
                f"El proyecto '{proyecto.key.value}' no declara la capacidad "
                f"'{agent_run_rules.REQUIRED_CAPABILITY.value}', necesaria para lanzar un agente."
            )

        # 5-7. La descripción se valida y se ata a la ejecución. Si no es la que
        #      la originó, aquí se acaba: sin proceso y sin registro.
        descripcion = agent_prompt.normalize_description(description)
        self._verify_task(ejecucion, descripcion, project_hint, plan_fingerprint, requested_by)

        # 8. El modelo sale del catálogo, del rol que la ejecución ya fijó.
        modelo = self._resolve_model(proyecto, ejecucion)

        # 9. El prompt lo construye el servidor, sin una sola ruta dentro.
        prompt = agent_prompt.build_prompt(
            project_key=proyecto.key,
            branch=ejecucion.branch.value,
            steps=ejecucion.steps,
            description=descripcion,
        )

        # 10-12. Dónde se ejecuta y con qué. Las comprobaciones de ruta y rama
        #        viven en el dominio; aquí solo se le da lo que necesita.
        invocacion = self._build_invocation(proyecto, workspace, ejecucion, modelo, prompt)

        # 13-14. Un agente por ejecución, y uno solo en toda la fábrica. Se toman
        #        siempre en el mismo orden —ejecución, luego global— porque un
        #        orden variable entre llamantes es como se produce un interbloqueo.
        try:
            with self._lock.hold(ejecucion.execution_id.value):
                try:
                    with self._lock.hold(GLOBAL_LOCK_KEY):
                        return self._run(
                            ejecucion=ejecucion,
                            workspace=workspace,
                            proyecto=proyecto,
                            modelo=modelo,
                            prompt=prompt,
                            invocacion=invocacion,
                            agent_run_request_id=agent_run_request_id,
                            requested_by=requested_by,
                        )
                except LockNotAvailableError as exc:
                    raise ConflictError(GLOBAL_LOCKED_MESSAGE) from exc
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

    def _verify_task(
        self,
        ejecucion: ExecutionRecord,
        descripcion: str,
        project_hint: ProjectKey | None,
        recibida: str,
        requested_by: str,
    ) -> None:
        """Ata la descripción recibida a la ejecución que la aprobó.

        Tres comprobaciones, todas en tiempo constante y todas obligatorias:

        1. El digest de la descripción coincide con el que la ejecución guardó.
        2. La huella del plan **recalculado** coincide con la de la ejecución.
        3. Y coincide también con la que envía el cliente.

        La primera es la que impide aprobar una tarea inocua y ejecutar otra: sin
        ella, cualquier texto que resolviera al mismo plan valdría. La tercera
        no autoriza nada — solo verifica que el cliente ejecuta el plan que vio.
        """
        digest = execution_rules.description_digest(descripcion)

        # El plan lo produce el servidor, siempre. Determinista y sin LLM.
        plan = self._planner.execute(
            WorkRequest(
                id=ejecucion.work_request_id,
                description=descripcion,
                project_hint=project_hint,
            )
        )
        calculada = execution_rules.plan_fingerprint(plan)

        coincide = (
            _matches(digest, ejecucion.description_digest)
            and _matches(calculada, ejecucion.plan_fingerprint)
            and _matches(calculada, recibida.strip().lower())
        )

        if not coincide:
            logger.info(
                "tarea_de_agente_no_coincide",
                execution_id=ejecucion.execution_id.value,
                requested_by=requested_by,
            )
            # Ni registro, ni proceso, ni pista de cuál era el valor correcto.
            raise ConflictError(MISMATCH_MESSAGE)

    @staticmethod
    def _resolve_model(proyecto: ProjectMetadata, ejecucion: ExecutionRecord) -> str:
        """Modelo del catálogo para el rol de la ejecución. Nunca del cliente.

        El rol lo fijó el Orchestrator al planificar, así que aquí no se elige
        nada: se busca. Si el catálogo no declara un modelo de Anthropic para ese
        rol, no se lanza nada — este adaptador solo sabe lanzar Claude Code.
        """
        for preferido in proyecto.preferred_agents:
            if preferido.role is ejecucion.agent and preferido.provider == (
                agent_run_rules.REQUIRED_PROVIDER
            ):
                return preferido.model
        raise ConflictError(NO_MODEL_MESSAGE)

    def _build_invocation(
        self,
        proyecto: ProjectMetadata,
        workspace: WorkspaceRecord,
        ejecucion: ExecutionRecord,
        modelo: str,
        prompt: str,
    ) -> AgentInvocation:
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
            return agent_target.build_agent_invocation(
                binary_path=self._binary_path,
                model=modelo,
                prompt=prompt,
                timeout_seconds=self._timeout_seconds,
                max_budget_usd=self._max_budget_usd,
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
        modelo: str,
        prompt: str,
        invocacion: AgentInvocation,
        agent_run_request_id: str,
        requested_by: str,
    ) -> AgentRunRecord:
        run_id = agent_run_rules.build_agent_run_id(agent_run_request_id)

        if self._runs.get(run_id) is not None:
            # Comprobación temprana para dar un 409 claro. La garantía real la da
            # `save_new`, que es atómica: esto solo evita trabajo inútil.
            raise ConflictError(DUPLICATE_MESSAGE)

        record = AgentRunRecord(
            agent_run_id=run_id,
            agent_run_request_id=agent_run_request_id,
            execution_id=ejecucion.execution_id.value,
            # Del registro del workspace, que es quien manda sobre su identidad.
            workspace_id=workspace.workspace_id,
            project_key=proyecto.key,
            model=modelo,
            status=AgentRunStatus.RUNNING,
            timeout_seconds=invocacion.timeout_seconds,
            started_at=datetime.now(UTC),
            requested_by=requested_by,
            # Del prompt solo su huella y su tamaño. El texto no se guarda.
            prompt_digest=agent_run_rules.prompt_digest(prompt),
            plan_fingerprint=ejecucion.plan_fingerprint,
            prompt_chars=len(prompt),
        )

        # El estado se persiste ANTES de lanzar nada: si el proceso del servidor
        # cae a mitad, queda el rastro en 'running' y se ve al consultar.
        try:
            self._runs.save_new(record)
        except AgentRunAlreadyExistsError as exc:
            raise ConflictError(DUPLICATE_MESSAGE) from exc

        logger.info(
            "agente_iniciado",
            agent_run_id=run_id.value,
            execution_id=record.execution_id,
            workspace_id=record.workspace_id.value,
            project=proyecto.key.value,
            model=modelo,
            timeout_seconds=record.timeout_seconds,
            requested_by=requested_by,
            # Ni la descripción ni el prompt: solo su huella y su tamaño.
            prompt_digest=record.prompt_digest,
            prompt_chars=record.prompt_chars,
        )

        resultado = self._executor.run(invocacion)

        # Los cambios se miden DESPUÉS de que el proceso termine, y también si
        # falló o venció el plazo: un agente interrumpido puede haber dejado
        # ficheros a medias, y eso es justo lo que hay que poder ver.
        cambios = self._changes.changes_in(workspace.path)

        estado = agent_run_rules.status_for(resultado.exit_code, resultado.timed_out)
        avisos = list(agent_run_rules.warnings_for(estado, cambios))
        if cambios is None:
            avisos.append(CHANGES_UNKNOWN_WARNING)

        terminado = replace(
            record,
            status=estado,
            finished_at=datetime.now(UTC),
            exit_code=resultado.exit_code,
            duration_ms=resultado.duration_ms,
            # Único camino de la salida del agente a un registro o a una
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
            changes=cambios,
            warnings=tuple(avisos),
        )
        self._runs.update(terminado)

        logger.info(
            "agente_terminado",
            agent_run_id=run_id.value,
            status=terminado.status.value,
            exit_code=terminado.exit_code,
            duration_ms=terminado.duration_ms,
            files_changed=(cambios.total_files if cambios is not None else None),
        )
        return terminado


def _matches(calculado: str, recibido: str) -> bool:
    """Comparación en tiempo constante.

    Ni el digest ni la huella son secretos, pero compararlos con `==` filtraría
    por tiempo cuántos caracteres iniciales acierta quien los envía, y eso
    convierte adivinarlos en un problema lineal en lugar de exponencial.
    """
    return hmac.compare_digest(calculado, recibido)
