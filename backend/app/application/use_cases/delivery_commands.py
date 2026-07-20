"""Caso de uso de la Entrega: verificar, commit, push y Pull Request tras el agente.

Es la fase posterior al agente (ADR 0011). Ocurre **entera en el servidor**: el
navegador nunca ve un token de GitHub ni habla con la forja. Solo se ejecuta si
un agente terminó `succeeded` y dejó cambios, y solo abre el Pull Request si el
gating de aprobación lo permite.

**Antes de tocar git**, la entrega ejecuta las verificaciones automáticas que el
catálogo declara para el proyecto —los mismos comandos, con las mismas
comprobaciones, que el Command Runner (ADR 0009)—. Si alguna falla, la entrega
entera se bloquea: no hay commit, no hay push y no se abre ningún Pull Request.

Lo que sigue estando fuera de alcance, sin excepción: fusionar el Pull Request,
hacer `push` a la rama principal, entregar una ejecución que no esté preparada o
cuyo agente no dejara cambios, tocar producción, y ejecutar cualquier comando
que el proyecto no haya declarado ya en `allowed_commands`.

La entrega es **síncrona**: cuando el método vuelve, las cuatro fases ya se han
resuelto y el resultado dice qué pasó en cada una. En cuanto una fase falla, las
siguientes se marcan `SKIPPED` y no se intenta nada más.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.application.use_cases.pr_review_commands import GeneratePullRequestReview
from app.core.exceptions import ConflictError, NotFoundError, NotImplementedAdapterError
from app.core.logging import get_logger
from app.domain.entities.agent_run import AgentRunRecord
from app.domain.entities.command_run import CommandRunStatus
from app.domain.entities.delivery import (
    DELIVERY_PHASE_ORDER,
    Delivery,
    DeliveryCommandKind,
    DeliveryCommandResult,
    DeliveryPhaseName,
    DeliveryPhaseResult,
    DeliveryPhaseStatus,
    DeliveryStatus,
)
from app.domain.entities.execution import ExecutionId, ExecutionRecord, ExecutionStatus
from app.domain.entities.pr_review import PullRequestReviewInput
from app.domain.entities.project_command import CommandName
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.workspace import WorkspaceRecord, WorktreeEntry
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_run_registry import AgentRunRegistry
from app.domain.ports.command_executor import CommandExecutor
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError
from app.domain.ports.delivery_progress import DeliveryProgress
from app.domain.ports.delivery_registry import DeliveryRegistry
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.git_provider import GitProvider, PullRequest
from app.domain.ports.git_publisher import GitPublisher, GitPublishError, is_publishable_branch
from app.domain.ports.llm_provider import LLMProviderError
from app.domain.ports.pr_diff_reader import PullRequestDiffReader
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.domain.services import (
    command_policy,
    command_run_rules,
    command_target,
    delivery_rules,
    output_safety,
    preparation_rules,
    verification_rules,
)

logger = get_logger(__name__)

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."

NOT_PREPARED_MESSAGE = (
    "La ejecución no está en estado 'prepared': no hay un workspace preparado que entregar."
)

UNMANAGED_WORKSPACE_MESSAGE = (
    "El workspace de la ejecución no figura en el registro de la fábrica. No se "
    "entrega nada desde un workspace no gestionado."
)

NOT_A_WORKTREE_MESSAGE = "El workspace no figura como worktree del repositorio; no se entrega nada."

PUSH_TO_MAIN_MESSAGE = (
    "La rama de la ejecución no es una rama 'ai/' o coincide con la principal. No "
    "se sube nada: la entrega nunca hace push a la rama principal."
)

LOCKED_MESSAGE = (
    "Ya hay un comando, un agente o una entrega en curso para esa ejecución. No "
    "se entrega nada ni se toca el bloqueo existente."
)


class PublishExecution:
    """Entrega los cambios de una ejecución: verificar, commit, push y Pull Request.

    No confía en el cliente para nada sensible: la ruta se resuelve
    `execution_id → ejecución → workspace`, la rama base sale del catálogo, y el
    mensaje de commit y el Pull Request se construyen de forma determinista.
    """

    def __init__(
        self,
        catalog: ProjectCatalog,
        executions: ExecutionRegistry,
        workspaces: WorkspaceRegistry,
        git: WorkspaceGit,
        agent_runs: AgentRunRegistry,
        publisher: GitPublisher,
        provider: GitProvider,
        lock: CommandLock,
        executor: CommandExecutor,
        *,
        diff_reader: PullRequestDiffReader | None = None,
        reviewer: GeneratePullRequestReview | None = None,
        deliveries: DeliveryRegistry | None = None,
        progress: DeliveryProgress | None = None,
    ) -> None:
        self._catalog = catalog
        self._executions = executions
        self._workspaces = workspaces
        self._git = git
        self._agent_runs = agent_runs
        self._publisher = publisher
        self._provider = provider
        self._lock = lock
        self._executor = executor
        # Revisor automático de Pull Requests (IA): opcionales a propósito, para
        # que quien construya la entrega sin ellos (por ejemplo, una prueba de
        # la fase de verificación) siga funcionando exactamente igual que antes
        # — sin ninguna revisión, y sin ningún aviso por su ausencia.
        self._diff_reader = diff_reader
        self._reviewer = reviewer
        # Registro de la entrega y progreso en curso: igual de opcionales, y por
        # el mismo motivo — sin ellos la entrega funciona exactamente igual que
        # antes de la fase 1 de ejecuciones en segundo plano, solo que nadie
        # puede consultar su desenlace ni su avance fuera de esta respuesta.
        self._deliveries = deliveries
        self._progress = progress

    async def execute(self, execution_id: str, *, requested_by: str) -> Delivery:
        # 1. La ejecución debe existir y estar preparada (tiene workspace).
        ejecucion = self._load_execution(execution_id)
        if ejecucion.status is not ExecutionStatus.PREPARED or ejecucion.workspace_id is None:
            raise ConflictError(NOT_PREPARED_MESSAGE)

        workspace = self._workspaces.get(ejecucion.workspace_id)
        if workspace is None:
            raise ConflictError(UNMANAGED_WORKSPACE_MESSAGE)

        # 2. El proyecto sale del registro de la ejecución, nunca del cliente.
        proyecto = self._catalog.get(ejecucion.project_key)
        if proyecto is None:
            raise ConflictError("El proyecto de la ejecución ya no está en el catálogo.")

        # 3. Gating de aprobación: riesgo medium/high/blocked exige aprobación
        #    humana previa antes de abrir el Pull Request.
        if not delivery_rules.approval_satisfied(ejecucion):
            raise ConflictError(delivery_rules.APPROVAL_REQUIRED_MESSAGE)

        # 4. Debe existir una ejecución de agente que terminara bien y dejara
        #    cambios. Sin eso no hay nada que entregar.
        run = delivery_rules.latest_deliverable_run(
            self._agent_runs.list_all(), ejecucion.execution_id.value
        )
        if run is None:
            raise ConflictError(delivery_rules.NO_ELIGIBLE_RUN_MESSAGE)

        # 5. La rama que se entrega es la 'ai/*' de la ejecución, nunca la base.
        rama = ejecucion.branch.value
        base = proyecto.default_branch
        if not is_publishable_branch(rama) or rama == base:
            raise ConflictError(PUSH_TO_MAIN_MESSAGE)

        # 6. Y el workspace debe ser ese worktree, descartando el principal por
        #    las mismas vías que el Command Runner (reutilizadas, no reescritas).
        entrada = self._verify_worktree(proyecto, workspace, ejecucion)

        mensaje = delivery_rules.build_commit_message(ejecucion)

        # 7. Una entrega por ejecución a la vez: el mismo bloqueo que usan el
        #    Command Runner y el agente, para no pisar el workspace.
        try:
            with self._lock.hold(ejecucion.execution_id.value):
                try:
                    entrega = await self._deliver(
                        ejecucion=ejecucion,
                        proyecto=proyecto,
                        workspace=workspace,
                        entrada=entrada,
                        run=run,
                        rama=rama,
                        base=base,
                        mensaje=mensaje,
                        requested_by=requested_by,
                    )
                finally:
                    # El progreso EN CURSO deja de existir en cuanto la entrega
                    # termina, con éxito o sin él: lo que queda para consultarla
                    # después es el registro, no este estado efímero.
                    if self._progress is not None:
                        self._progress.clear(ejecucion.execution_id.value)
        except LockNotAvailableError as exc:
            raise ConflictError(LOCKED_MESSAGE) from exc

        if self._deliveries is not None:
            self._deliveries.save(entrega)
        return entrega

    # --- Interno ------------------------------------------------------------

    def _load_execution(self, execution_id: str) -> ExecutionRecord:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso.
            raise NotFoundError(EXECUTION_NOT_FOUND) from exc

        record = self._executions.get(identificador)
        if record is None:
            raise NotFoundError(EXECUTION_NOT_FOUND)
        return record

    def _verify_worktree(
        self,
        proyecto: ProjectMetadata,
        workspace: WorkspaceRecord,
        ejecucion: ExecutionRecord,
    ) -> WorktreeEntry:
        """Comprueba que el workspace es el worktree 'ai/' de esta ejecución.

        Se apoya en `git worktree list` real y en `resolve_workdir`, que descarta
        el repositorio principal y la rama base por cinco vías distintas; aquí
        solo se traduce su rechazo a un 409 con el mensaje intacto (sin rutas).

        Devuelve la entrada del worktree: la fase de verificación la reutiliza
        para construir sus invocaciones, en vez de volver a llamar a git.
        """
        entrada = command_target.find_worktree(
            self._git.list_worktrees(proyecto.local_path), workspace.path
        )
        if entrada is None:
            raise ConflictError(NOT_A_WORKTREE_MESSAGE)

        try:
            command_target.resolve_workdir(
                workspace_path=workspace.path,
                project_local_path=proyecto.local_path,
                project_workspace_path=proyecto.workspace_path,
                worktree=entrada,
                execution_branch=ejecucion.branch.value,
                default_branch=proyecto.default_branch,
                workdir=".",
            )
        except command_target.CommandTargetError as exc:
            raise ConflictError(str(exc)) from exc

        return entrada

    async def _deliver(
        self,
        *,
        ejecucion: ExecutionRecord,
        proyecto: ProjectMetadata,
        workspace: WorkspaceRecord,
        entrada: WorktreeEntry,
        run: AgentRunRecord,
        rama: str,
        base: str,
        mensaje: str,
        requested_by: str,
    ) -> Delivery:
        inicio = datetime.now(UTC)
        logger.info(
            "entrega_iniciada",
            execution_id=ejecucion.execution_id.value,
            project=proyecto.key.value,
            branch=rama,
            base=base,
            agent_run_id=run.agent_run_id.value,
            requested_by=requested_by,
        )

        self._announce(ejecucion, DeliveryPhaseName.VERIFY)
        verify, command_results = self._run_verifications(proyecto, workspace, ejecucion, entrada)
        if not verify.succeeded:
            return self._result(
                ejecucion, rama, base, mensaje, inicio, [verify], None, command_results
            )

        self._announce(ejecucion, DeliveryPhaseName.COMMIT)
        commit = self._run_commit(workspace, rama, mensaje)
        if not commit.succeeded:
            return self._result(
                ejecucion, rama, base, mensaje, inicio, [verify, commit], None, command_results
            )

        self._announce(ejecucion, DeliveryPhaseName.PUSH)
        push = self._run_push(proyecto, rama)
        if not push.succeeded:
            return self._result(
                ejecucion,
                rama,
                base,
                mensaje,
                inicio,
                [verify, commit, push],
                None,
                command_results,
            )

        self._announce(ejecucion, DeliveryPhaseName.PULL_REQUEST)
        pr_result, pull_request = await self._run_pull_request(ejecucion, proyecto, run, rama, base)

        avisos: tuple[str, ...] = ()
        if pr_result.succeeded and pull_request is not None:
            avisos = await self._maybe_generate_review(
                ejecucion=ejecucion,
                workspace=workspace,
                run=run,
                rama=rama,
                base=base,
                pull_request=pull_request,
            )

        return self._result(
            ejecucion,
            rama,
            base,
            mensaje,
            inicio,
            [verify, commit, push, pr_result],
            pull_request,
            command_results,
            avisos,
        )

    def _announce(self, ejecucion: ExecutionRecord, phase: DeliveryPhaseName) -> None:
        """Avisa que la entrega ha empezado `phase`, si hay alguien escuchando."""
        if self._progress is not None:
            self._progress.set_phase(ejecucion.execution_id.value, phase)

    def _run_verifications(
        self,
        proyecto: ProjectMetadata,
        workspace: WorkspaceRecord,
        ejecucion: ExecutionRecord,
        entrada: WorktreeEntry,
    ) -> tuple[DeliveryPhaseResult, tuple[DeliveryCommandResult, ...]]:
        """Prepara dependencias y ejecuta las verificaciones. Bloquea si algo falla.

        Antes de cada verificación que lo necesite corre su preparación —'uv
        sync' para lint/typecheck/test, 'npm ci' para build (ver
        `preparation_rules.preparation_commands`)—. Si una preparación falla, la
        entrega se bloquea igual que si fallara una verificación: ni commit, ni
        push, ni Pull Request, y las verificaciones que dependían de ella no
        llegan a intentarse.

        Solo corren los comandos que `verification_rules.verification_commands`
        y `preparation_rules.preparation_commands` autorizan: declarados en el
        catálogo, no bloqueados y con la capacidad que exijan. Es exactamente el
        mismo camino que el Command Runner —mismo `command_policy`, mismo
        `command_target`, mismo plazo por comando— sin volver a lanzar un
        `RunCommand` porque ya se sostiene el bloqueo de la ejecución: reentrar
        en él se bloquearía a sí mismo.

        No se acepta ningún comando fuera de ese conjunto, ni argumentos nuevos:
        lo único que corre es lo que ya estaba autorizado, y solo los dos
        comandos de preparación salen a la red (ver
        `command_run_rules.requires_network`).
        """
        nombres = verification_rules.verification_commands(proyecto.commands, proyecto.capabilities)
        if not nombres:
            return (
                DeliveryPhaseResult(
                    DeliveryPhaseName.VERIFY,
                    DeliveryPhaseStatus.SUCCEEDED,
                    "El proyecto no declara comandos de verificación ejecutables.",
                ),
                (),
            )

        preparaciones = preparation_rules.preparation_commands(
            nombres, proyecto.commands, proyecto.capabilities
        )

        resultados: list[DeliveryCommandResult] = []

        for nombre in preparaciones:
            resultado = self._run_command(
                proyecto, workspace, ejecucion, entrada, nombre, DeliveryCommandKind.PREPARE
            )
            if resultado is None:  # pragma: no cover - preparation_commands ya lo comprobó
                continue
            resultados.append(resultado)
            if resultado.status is not CommandRunStatus.SUCCEEDED:
                return (
                    DeliveryPhaseResult(
                        DeliveryPhaseName.VERIFY,
                        DeliveryPhaseStatus.FAILED,
                        "Preparación fallida: " + nombre.value + ". No se hace "
                        "commit, ni push, ni se abre ningún Pull Request.",
                    ),
                    tuple(resultados),
                )

        fallidos: list[str] = []
        for nombre in nombres:
            resultado = self._run_command(
                proyecto, workspace, ejecucion, entrada, nombre, DeliveryCommandKind.VERIFY
            )
            if resultado is None:  # pragma: no cover - verification_commands ya lo comprobó
                continue
            resultados.append(resultado)
            if resultado.status is not CommandRunStatus.SUCCEEDED:
                fallidos.append(nombre.value)

        if fallidos:
            return (
                DeliveryPhaseResult(
                    DeliveryPhaseName.VERIFY,
                    DeliveryPhaseStatus.FAILED,
                    "Verificación fallida: " + ", ".join(fallidos) + ". No se hace "
                    "commit, ni push, ni se abre ningún Pull Request.",
                ),
                tuple(resultados),
            )

        return (
            DeliveryPhaseResult(DeliveryPhaseName.VERIFY, DeliveryPhaseStatus.SUCCEEDED),
            tuple(resultados),
        )

    def _run_command(
        self,
        proyecto: ProjectMetadata,
        workspace: WorkspaceRecord,
        ejecucion: ExecutionRecord,
        entrada: WorktreeEntry,
        nombre: CommandName,
        kind: DeliveryCommandKind,
    ) -> DeliveryCommandResult | None:
        """Ejecuta un único comando del catálogo (preparación o verificación).

        Reutiliza `command_target.known_paths` para redactar la misma salida que
        guardaría el Command Runner: acotada, sin rutas absolutas ni secretos
        (`output_safety.safe_output`), nunca la salida cruda del proceso.
        """
        comando = proyecto.commands.get(nombre)
        if comando is None:  # pragma: no cover - quien llama ya comprobó que existe
            return None

        # Se reaplica la política aunque el catálogo ya la validó al cargarse:
        # es barata, y así este punto no depende de cuándo se validó.
        command_policy.validate_command(comando)

        invocacion = command_target.build_invocation(
            command=comando,
            timeout_seconds=command_run_rules.timeout_for(nombre),
            workspace_path=workspace.path,
            project_local_path=proyecto.local_path,
            project_workspace_path=proyecto.workspace_path,
            worktree=entrada,
            execution_branch=ejecucion.branch.value,
            default_branch=proyecto.default_branch,
            network=command_run_rules.requires_network(nombre),
        )
        resultado = self._executor.run(invocacion)
        estado = command_run_rules.status_for(resultado.exit_code, resultado.timed_out)

        evento = (
            "preparacion_entrega" if kind is DeliveryCommandKind.PREPARE else "verificacion_entrega"
        )
        logger.info(
            evento,
            execution_id=ejecucion.execution_id.value,
            project=proyecto.key.value,
            command=nombre.value,
            status=estado.value,
        )

        salida = output_safety.safe_output(
            resultado.stdout,
            resultado.stderr,
            known_paths=command_target.known_paths(
                workspace_path=workspace.path,
                project_local_path=proyecto.local_path,
                project_workspace_path=proyecto.workspace_path,
            ),
        )

        return DeliveryCommandResult(
            kind=kind,
            command_name=nombre,
            status=estado,
            exit_code=resultado.exit_code,
            output=salida,
        )

    def _run_commit(
        self, workspace: WorkspaceRecord, rama: str, mensaje: str
    ) -> DeliveryPhaseResult:
        try:
            self._publisher.commit_all(workspace_path=workspace.path, branch=rama, message=mensaje)
        except GitPublishError as exc:
            return DeliveryPhaseResult(
                DeliveryPhaseName.COMMIT, DeliveryPhaseStatus.FAILED, str(exc)
            )
        return DeliveryPhaseResult(DeliveryPhaseName.COMMIT, DeliveryPhaseStatus.SUCCEEDED)

    def _run_push(self, proyecto: ProjectMetadata, rama: str) -> DeliveryPhaseResult:
        try:
            self._publisher.push_branch(repository=proyecto.local_path, branch=rama)
        except GitPublishError as exc:
            return DeliveryPhaseResult(DeliveryPhaseName.PUSH, DeliveryPhaseStatus.FAILED, str(exc))
        return DeliveryPhaseResult(DeliveryPhaseName.PUSH, DeliveryPhaseStatus.SUCCEEDED)

    async def _run_pull_request(
        self,
        ejecucion: ExecutionRecord,
        proyecto: ProjectMetadata,
        run: AgentRunRecord,
        rama: str,
        base: str,
    ) -> tuple[DeliveryPhaseResult, PullRequest | None]:
        titulo = delivery_rules.build_pull_request_title(ejecucion)
        cuerpo = delivery_rules.build_pull_request_body(ejecucion, run)
        try:
            pull_request = await self._provider.open_pull_request(
                proyecto.repository,
                branch=rama,
                base=base,
                title=titulo,
                body=cuerpo,
            )
        except GitPublishError as exc:
            return (
                DeliveryPhaseResult(
                    DeliveryPhaseName.PULL_REQUEST, DeliveryPhaseStatus.FAILED, str(exc)
                ),
                None,
            )
        return (
            DeliveryPhaseResult(DeliveryPhaseName.PULL_REQUEST, DeliveryPhaseStatus.SUCCEEDED),
            pull_request,
        )

    async def _maybe_generate_review(
        self,
        *,
        ejecucion: ExecutionRecord,
        workspace: WorkspaceRecord,
        run: AgentRunRecord,
        rama: str,
        base: str,
        pull_request: PullRequest,
    ) -> tuple[str, ...]:
        """Genera la revisión automática del Pull Request recién abierto.

        Es una fase auxiliar, fuera de las cuatro fases de la Entrega (ADR
        0011): corre solo si el Pull Request se abrió con éxito, y su fallo
        **nunca** deshace el commit, el push ni el Pull Request ya hechos.
        Sin `diff_reader` ni `reviewer` configurados (pruebas que no los
        pasan, o instancias sin revisión automática activada) no ocurre nada,
        ni un aviso: es el mismo estado que sin este apartado.
        """
        if self._diff_reader is None or self._reviewer is None:
            return ()

        diff = self._diff_reader.diff(workspace_path=workspace.path, base_branch=base, branch=rama)
        if diff is None:
            return (
                "No se ha podido calcular el diff del Pull Request: no se generó "
                "ninguna revisión automática.",
            )

        try:
            review_input = PullRequestReviewInput(
                title=delivery_rules.build_pull_request_title(ejecucion),
                description=delivery_rules.build_pull_request_body(ejecucion, run),
                changed_files=diff.changed_files,
                diff=diff.diff,
            )
            await self._reviewer.execute(
                execution_id=ejecucion.execution_id.value,
                pull_request=pull_request,
                review_input=review_input,
            )
        except NotImplementedAdapterError:
            # La revisión automática no está activada en esta instancia: es un
            # estado normal, no una anomalía que merezca un aviso.
            return ()
        except (DomainValidationError, LLMProviderError) as exc:
            logger.warning(
                "revision_pr_fallida",
                execution_id=ejecucion.execution_id.value,
                error=type(exc).__name__,
            )
            return ("No se ha podido generar la revisión automática del Pull Request.",)

        return ()

    def _result(
        self,
        ejecucion: ExecutionRecord,
        rama: str,
        base: str,
        mensaje: str,
        inicio: datetime,
        hechas: list[DeliveryPhaseResult],
        pull_request: PullRequest | None,
        command_results: tuple[DeliveryCommandResult, ...] = (),
        warnings: tuple[str, ...] = (),
    ) -> Delivery:
        """Ensambla la entrega, completando con `SKIPPED` las fases no intentadas.

        En cuanto una fase falla, las que faltan se marcan `SKIPPED`: no se
        intenta subir sin commit, ni abrir un PR sin push. El estado global sale
        de las fases, no se pasa aparte, para que no puedan discrepar.
        """
        realizadas = {f.name for f in hechas}
        fases = list(hechas)
        for nombre in DELIVERY_PHASE_ORDER:
            if nombre not in realizadas:
                fases.append(DeliveryPhaseResult(nombre, DeliveryPhaseStatus.SKIPPED))

        estado = (
            DeliveryStatus.SUCCEEDED if all(f.succeeded for f in fases) else DeliveryStatus.FAILED
        )
        entrega = Delivery(
            execution_id=ejecucion.execution_id.value,
            project_key=ejecucion.project_key,
            branch=rama,
            base_branch=base,
            status=estado,
            phases=tuple(fases),
            commit_message=mensaje,
            started_at=inicio,
            finished_at=datetime.now(UTC),
            pull_request=pull_request,
            command_results=command_results,
            warnings=warnings,
        )
        logger.info(
            "entrega_terminada",
            execution_id=ejecucion.execution_id.value,
            status=entrega.status.value,
            pull_request_number=(pull_request.number if pull_request is not None else None),
        )
        return entrega
