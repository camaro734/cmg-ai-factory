"""Schemas de entrada/salida de la API v1.

Separados de las entidades del dominio a propósito: el contrato HTTP puede
evolucionar sin arrastrar al dominio, y así se controla qué se expone.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.application.use_cases.deploy_commands import DeliveryDecision
from app.application.use_cases.provider_model_queries import ProviderModelsView
from app.application.use_cases.resolve_block import AppliedResolution
from app.domain.entities.agent import AgentRole
from app.domain.entities.agent_run import AgentRunRecord, AgentRunStatus, WorkspaceChanges
from app.domain.entities.ai_provider import (
    MAX_RETRIES,
    MAX_TIMEOUT_SECONDS,
    MIN_RETRIES,
    MIN_TIMEOUT_SECONDS,
    AIProviderId,
    AIProviderSettings,
    ProviderConnectionTestResult,
    get_definition,
)
from app.domain.entities.command_run import CommandRunRecord, CommandRunStatus
from app.domain.entities.delivery import (
    Delivery,
    DeliveryPhaseName,
    DeliveryPhaseStatus,
    DeliveryStatus,
)
from app.domain.entities.deploy import DeployPhaseName, DeployPhaseStatus, DeployRun, DeployStatus
from app.domain.entities.execution import Execution, ExecutionStatus
from app.domain.entities.execution_plan import (
    BlockCategory,
    ExecutionPlan,
    PlanStepKind,
    RiskLevel,
)
from app.domain.entities.pipeline import (
    DesignPhase,
    DesignStatus,
    PipelinePhaseName,
    PipelinePhaseResult,
    PipelinePhaseStatus,
    PipelineRun,
    PipelineStatus,
    ResearchPhase,
    ResearchStatus,
    SecurityOutcome,
    VerificationRecord,
)
from app.domain.entities.pr_review import PullRequestReview, PullRequestReviewVerdict
from app.domain.entities.project_command import ProjectCommandSet
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.repository_status import RepositoryStatus
from app.domain.entities.run_status import RunStatus
from app.domain.entities.workspace import Workspace
from app.domain.ports.git_provider import PullRequest
from app.domain.ports.role_agent import (
    BlockResolution,
    RequestRefinement,
    ResolutionOption,
    ResolutionOptionType,
)
from app.domain.ports.team_roster import TeamMember
from app.domain.services import execution_rules


class HealthResponse(BaseModel):
    """Respuesta pública: nada más que el estado."""

    status: str


class StatusResponse(BaseModel):
    """Respuesta autenticada, con los detalles de la instancia."""

    status: str
    version: str
    environment: str


class MeResponse(BaseModel):
    """Identidad autenticada de la petición: quién es y con qué rol.

    Es lo que permite al frontend decidir si mostrar el botón de aprobación
    reforzada de riesgo alto: solo con `role == "admin"`.
    """

    principal_id: str
    role: str


# --- Catálogo de proyectos -------------------------------------------------
#
# Estos schemas NO tienen campos para local_path, workspace_path ni la URL del
# repositorio. No es un olvido: son datos de la máquina que la API no expone.


class ProjectToolchainResponse(BaseModel):
    package_managers: list[str]
    test_framework: str | None
    linter: str | None
    type_checker: str | None
    python_version: str | None
    node_version: str | None


class PreferredAgentResponse(BaseModel):
    role: AgentRole
    provider: str
    model: str


class ProjectSummaryResponse(BaseModel):
    key: ProjectKey
    name: str
    languages: list[str]
    frameworks: list[str]
    uses_docker: bool
    capabilities: list[str]

    @classmethod
    def from_entity(cls, project: ProjectMetadata) -> ProjectSummaryResponse:
        return cls(
            key=project.key,
            name=project.name,
            languages=list(project.languages),
            frameworks=list(project.frameworks),
            uses_docker=project.uses_docker,
            capabilities=sorted(c.value for c in project.capabilities.declared),
        )


class ProjectListResponse(BaseModel):
    projects: list[ProjectSummaryResponse]


class ProjectDetailResponse(ProjectSummaryResponse):
    default_branch: str
    production_access: bool
    toolchain: ProjectToolchainResponse
    preferred_agents: list[PreferredAgentResponse]
    # Solo los NOMBRES de los comandos. Los argumentos exigen permiso de admin.
    available_commands: list[str]

    @classmethod
    def from_entity(cls, project: ProjectMetadata) -> ProjectDetailResponse:
        return cls(
            key=project.key,
            name=project.name,
            languages=list(project.languages),
            frameworks=list(project.frameworks),
            uses_docker=project.uses_docker,
            capabilities=sorted(c.value for c in project.capabilities.declared),
            default_branch=project.default_branch,
            production_access=project.production_access,
            toolchain=ProjectToolchainResponse(
                package_managers=list(project.toolchain.package_managers),
                test_framework=project.toolchain.test_framework,
                linter=project.toolchain.linter,
                type_checker=project.toolchain.type_checker,
                python_version=project.toolchain.python_version,
                node_version=project.toolchain.node_version,
            ),
            preferred_agents=[
                PreferredAgentResponse(role=a.role, provider=a.provider, model=a.model)
                for a in project.preferred_agents
            ],
            available_commands=sorted(name.value for name in project.commands.names),
        )


class RepositoryStatusResponse(BaseModel):
    exists: bool
    is_git_repository: bool
    default_branch: str
    current_branch: str | None
    is_on_default_branch: bool | None
    is_clean: bool | None
    ahead: int | None
    behind: int | None
    remote_matches_catalog: bool | None
    warnings: list[str]

    @classmethod
    def from_entity(cls, status: RepositoryStatus) -> RepositoryStatusResponse:
        return cls(
            exists=status.exists,
            is_git_repository=status.is_git_repository,
            default_branch=status.default_branch,
            current_branch=status.current_branch,
            is_on_default_branch=status.is_on_default_branch,
            is_clean=status.is_clean,
            ahead=status.ahead,
            behind=status.behind,
            remote_matches_catalog=status.remote_matches_catalog,
            warnings=list(status.warnings),
        )


class ProjectCommandResponse(BaseModel):
    name: str
    argv: list[str]
    workdir: str


class ProjectCommandsResponse(BaseModel):
    """Comandos declarados. La API nunca los ejecuta."""

    project: ProjectKey
    commands: list[ProjectCommandResponse]

    @classmethod
    def from_entity(
        cls, project_key: ProjectKey, command_set: ProjectCommandSet
    ) -> ProjectCommandsResponse:
        return cls(
            project=project_key,
            commands=[
                ProjectCommandResponse(
                    name=command.name.value,
                    argv=list(command.argv),
                    workdir=command.workdir,
                )
                for command in command_set.commands
            ],
        )


class PlanRequest(BaseModel):
    # Se recortan los espacios antes de validar: sin esto, una descripción de
    # solo espacios superaba min_length y reventaba después en la invariante del
    # dominio, devolviendo un 500 en lugar de un 422.
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    project_hint: ProjectKey | None = None
    request_id: str | None = None
    # Toggle "Tarea visual" (ADR 0019): preferencia del usuario. `None` deja
    # decidir a la heurística del planner; `True`/`False` la fuerza.
    visual: bool | None = None
    # Toggle "Investigar antes" (ADR 0020): misma semántica que `visual`.
    research: bool | None = None


# --- Refinamiento de la petición (paso previo al plan, ADR 0013) -----------
#
# `outcome` amplía las tres salidas del dominio con `unavailable`: no es un
# desenlace del análisis, sino la señal de que el CTO no pudo correr (su
# proveedor no está configurado). El cliente la trata como "planifica directo,
# sin refinar", de modo que el paso nunca bloquea.

REFINE_OUTCOME_UNAVAILABLE = "unavailable"


class RefinementAnswerSchema(BaseModel):
    """Una respuesta previa del usuario, para iterar el refinamiento."""

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class RefineRequestSchema(BaseModel):
    """Petición de refinamiento: la descripción, el proyecto y el hilo de Q&A.

    Igual criterio que `PlanRequest`: la descripción se recorta antes de validar
    para que una de solo espacios sea un 422 limpio, no un 500 más adentro. Las
    respuestas previas van acotadas en número: el cliente limita las rondas, y
    esto pone un techo duro por si acaso.
    """

    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    project_hint: ProjectKey | None = None
    request_id: str | None = None
    answers: Annotated[list[RefinementAnswerSchema], Field(max_length=12)] = []


class RefinementQuestionResponse(BaseModel):
    question: str
    options: list[str]


class RefineResponse(BaseModel):
    outcome: str
    refined_description: str | None
    questions: list[RefinementQuestionResponse]
    reason: str | None

    @classmethod
    def from_refinement(cls, refinement: RequestRefinement) -> RefineResponse:
        return cls(
            outcome=refinement.kind.value,
            refined_description=refinement.refined_description,
            questions=[
                RefinementQuestionResponse(question=q.question, options=list(q.options))
                for q in refinement.questions
            ],
            reason=refinement.reason,
        )

    @classmethod
    def unavailable(cls) -> RefineResponse:
        """El refinamiento no está disponible: el cliente planifica directo."""
        return cls(
            outcome=REFINE_OUTCOME_UNAVAILABLE,
            refined_description=None,
            questions=[],
            reason=None,
        )


class PlanStepResponse(BaseModel):
    order: int
    description: str
    # Código estable de la fase. Es lo único de un paso que se puede persistir y
    # correlacionar después: la descripción incrusta la petición del usuario.
    kind: PlanStepKind


class ExecutionPlanResponse(BaseModel):
    work_request_id: str
    project: ProjectKey
    agent: AgentRole
    provider: str
    model: str
    risk: RiskLevel
    requires_human_approval: bool
    steps: list[PlanStepResponse]
    rationale: list[str]
    unblock_condition: str | None
    # Vocabulario cerrado, pensado para la ventana de confirmación reforzada de
    # un plan de riesgo alto: qué se prevé que se vea afectado y qué medidas de
    # seguridad exige antes de aprobarlo.
    affected_areas: list[str]
    required_security_measures: list[str]
    # Regla que clasificó el plan, en lenguaje claro; y, si está bloqueado, la
    # categoría del bloqueo (gobierna qué resolución admite, ADR 0016).
    classification_rule: str
    block_category: BlockCategory | None
    # La tarea es visual (ADR 0019): el planificador lo muestra y el pipeline
    # insertará la fase de diseño. No entra en la huella: es informativo.
    visual: bool
    # La tarea lleva investigación previa (ADR 0020). Mismo contrato que `visual`.
    research: bool
    # Huella del plan (sha256), la misma que exige `CreateExecutionRequest`. Es un
    # digest, no un secreto: se expone para que el cliente pueda ejecutar el plan
    # que vio sin tener que reimplementar la receta del hash. El servidor la
    # recalcula y la compara al crear la ejecución (ver ADR 0008).
    plan_fingerprint: str

    @classmethod
    def from_entity(cls, plan: ExecutionPlan) -> ExecutionPlanResponse:
        return cls(
            work_request_id=plan.work_request_id,
            project=plan.project,
            agent=plan.agent,
            provider=plan.provider,
            model=plan.model,
            risk=plan.risk,
            requires_human_approval=plan.requires_human_approval,
            steps=[
                PlanStepResponse(order=step.order, description=step.description, kind=step.kind)
                for step in plan.steps
            ],
            rationale=list(plan.rationale),
            unblock_condition=plan.unblock_condition,
            affected_areas=list(plan.affected_areas),
            required_security_measures=list(plan.required_security_measures),
            classification_rule=plan.classification_rule,
            block_category=plan.block_category,
            visual=plan.visual,
            research=plan.research,
            plan_fingerprint=execution_rules.plan_fingerprint(plan),
        )


# --- Workspaces ------------------------------------------------------------
#
# Igual que en el catálogo: estos schemas NO tienen campo para la ruta del
# workspace. Es deliberado y hay un test que lo comprueba (ADR 0006, ADR 0007).
# La ruta absoluta solo aparece en los logs del servidor.


class CreateWorkspaceRequest(BaseModel):
    """Petición de creación.

    `created_by` NO se acepta del cliente: se toma de la identidad autenticada,
    para que nadie pueda atribuir un workspace a otra persona.
    """

    project_key: ProjectKey
    branch: Annotated[str, StringConstraints(min_length=4, max_length=120, strip_whitespace=True)]


class WorkspaceResponse(BaseModel):
    workspace_id: str
    project_key: ProjectKey
    branch: str
    base_branch: str
    exists: bool
    clean: bool | None
    created_at: datetime
    created_by: str
    warnings: list[str]

    @classmethod
    def from_entity(cls, workspace: Workspace) -> WorkspaceResponse:
        record = workspace.record
        return cls(
            workspace_id=record.workspace_id.value,
            project_key=record.project_key,
            branch=record.branch.value,
            base_branch=record.base_branch,
            exists=workspace.exists,
            clean=workspace.clean,
            created_at=record.created_at,
            created_by=record.created_by,
            warnings=list(workspace.warnings),
        )


class WorkspaceListResponse(BaseModel):
    workspaces: list[WorkspaceResponse]


# --- Resolución de bloqueos (ADR 0016) --------------------------------------


class ResolveBlockRequest(BaseModel):
    """Pide la resolución asistida de una petición bloqueada."""

    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    project_hint: ProjectKey | None = None


class ResolutionOptionResponse(BaseModel):
    type: ResolutionOptionType
    title: str
    implication: str
    risk: RiskLevel
    justification: str | None = None
    reformulated_description: str | None = None
    safe_description: str | None = None
    pending_note: str | None = None

    @classmethod
    def from_entity(cls, option: ResolutionOption) -> ResolutionOptionResponse:
        return cls(
            type=option.type,
            title=option.title,
            implication=option.implication,
            risk=option.risk,
            justification=option.justification,
            reformulated_description=option.reformulated_description,
            safe_description=option.safe_description,
            pending_note=option.pending_note,
        )

    def to_entity(self) -> ResolutionOption:
        return ResolutionOption(
            type=self.type,
            title=self.title,
            implication=self.implication,
            risk=self.risk,
            justification=self.justification,
            reformulated_description=self.reformulated_description,
            safe_description=self.safe_description,
            pending_note=self.pending_note,
        )


class BlockResolutionResponse(BaseModel):
    business_reason: str
    options: list[ResolutionOptionResponse]

    @classmethod
    def from_entity(cls, resolution: BlockResolution) -> BlockResolutionResponse:
        return cls(
            business_reason=resolution.business_reason,
            options=[ResolutionOptionResponse.from_entity(o) for o in resolution.options],
        )


class ApplyResolutionRequest(BaseModel):
    """Aplica la opción de resolución que eligió el administrador."""

    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    project_hint: ProjectKey | None = None
    option: ResolutionOptionResponse
    options_offered: list[ResolutionOptionType] = []


class AppliedResolutionResponse(BaseModel):
    action: str
    executable_plan: ExecutionPlanResponse | None
    unblocked: bool
    pending_note: str | None

    @classmethod
    def from_entity(cls, applied: AppliedResolution) -> AppliedResolutionResponse:
        return cls(
            action=applied.action.value,
            executable_plan=(
                None
                if applied.executable_plan is None
                else ExecutionPlanResponse.from_entity(applied.executable_plan)
            ),
            unblocked=applied.unblocked,
            pending_note=applied.pending_note,
        )


# --- Ejecuciones -----------------------------------------------------------
#
# Igual que en workspaces: sin rutas, sin stderr, sin secretos. Y además sin la
# descripción de la petición y sin el texto de los pasos —que la incrusta—: de la
# primera sale un digest, y de los segundos sus fases como código estable
# (ADR 0008). Un test recorre las respuestas comprobando que no se filtra nada.


class CreateExecutionRequest(BaseModel):
    """Petición de ejecución de un plan ya creado.

    Solo se aceptan los datos con los que el servidor **recalcula** el plan. Ni
    `risk`, ni `steps`, ni `requires_human_approval`, ni el proyecto resuelto:
    aceptarlos permitiría ejecutar un plan distinto del que clasificaron las
    reglas. `plan_fingerprint` no es un dato de entrada del plan, sino la
    comprobación de que el cliente vio exactamente el mismo que se recalcula.

    `created_by` tampoco se acepta: sale de la credencial autenticada.
    """

    work_request_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    project_hint: ProjectKey | None = None
    plan_fingerprint: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=64, max_length=64)
    ]
    # Desbloqueo por administrador (ADR 0016). Solo un administrador con permiso
    # `unblock:plan` puede ponerlo a `true`; el endpoint lo comprueba y exige la
    # justificación. Para el resto de ejecuciones es `false` y no cambia nada.
    unblocked: bool = False
    unblock_justification: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None
    ) = None
    # Toggle "Tarea visual" (ADR 0019): preferencia del usuario. El servidor
    # recalcula el valor autoritativo (heurística + esta preferencia) y lo
    # persiste; no se confía en el cliente. `None` deja decidir a la heurística.
    visual: bool | None = None
    # Toggle "Investigar antes" (ADR 0020): misma semántica que `visual`.
    research: bool | None = None
    # Toggle "Publicar automáticamente" (ADR 0022): preferencia EXPLÍCITA del
    # creador — la aprobación humana movida al principio. El endpoint exige el
    # permiso de entrega (`run:delivery`): publicar sin pausa es un acto de
    # quien puede publicar.
    auto_publish: bool = False


class ApproveExecutionRequest(BaseModel):
    """Aprobación de una ejecución `pending_approval`.

    Para riesgo medio, ambos campos pueden omitirse: la confirmación simple es
    invocar el endpoint, ya restringido a administración. Para riesgo alto,
    `confirmed` debe ser `true` y `confirmation_phrase` debe coincidir
    literalmente con la frase de aprobación reforzada (ver
    `execution_commands.HIGH_RISK_CONFIRMATION_PHRASE`); si no coincide, 409.

    Ambos campos tienen valor por defecto: el cuerpo entero es opcional, así
    que una petición sin cuerpo nunca produce 422 por sí sola. Si la ejecución
    no existe, el 404 llega antes que cualquier comprobación de riesgo.
    """

    confirmed: bool = False
    confirmation_phrase: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=200)
    ] = ""


class ExecutionStepResponse(BaseModel):
    """Fase de la ejecución. Sin `description`: eso es del plan, no del registro."""

    order: int
    kind: PlanStepKind


class ExecutionResponse(BaseModel):
    execution_id: str
    work_request_id: str
    project_key: ProjectKey
    agent: AgentRole
    risk: RiskLevel
    requires_human_approval: bool
    status: ExecutionStatus
    branch: str
    steps: list[ExecutionStepResponse]
    step_count: int
    plan_fingerprint: str
    description_digest: str
    created_at: datetime
    created_by: str
    updated_at: datetime
    approved_at: datetime | None
    approved_by: str | None
    cancelled_at: datetime | None
    cancelled_by: str | None
    workspace_id: str | None
    failure_reason: str | None
    warnings: list[str]
    # La tarea es visual (ADR 0019): el pipeline insertará la fase de diseño.
    visual: bool
    # La tarea lleva investigación previa (ADR 0020).
    research: bool
    # La tarea publicará sola al terminar en verde (ADR 0022).
    auto_publish: bool

    @classmethod
    def from_entity(cls, execution: Execution) -> ExecutionResponse:
        record = execution.record
        return cls(
            execution_id=record.execution_id.value,
            work_request_id=record.work_request_id,
            project_key=record.project_key,
            agent=record.agent,
            risk=record.risk,
            requires_human_approval=record.requires_human_approval,
            status=record.status,
            branch=record.branch.value,
            steps=[
                ExecutionStepResponse(order=step.order, kind=step.kind) for step in record.steps
            ],
            step_count=record.step_count,
            plan_fingerprint=record.plan_fingerprint,
            description_digest=record.description_digest,
            created_at=record.created_at,
            created_by=record.created_by,
            updated_at=record.updated_at,
            approved_at=record.approved_at,
            approved_by=record.approved_by,
            cancelled_at=record.cancelled_at,
            cancelled_by=record.cancelled_by,
            workspace_id=(record.workspace_id.value if record.workspace_id is not None else None),
            failure_reason=record.failure_reason,
            warnings=list(execution.warnings),
            visual=record.visual,
            research=record.research,
            auto_publish=record.auto_publish,
        )


class ExecutionListResponse(BaseModel):
    executions: list[ExecutionResponse]


# --- Ejecuciones de comando ------------------------------------------------
#
# Sin rutas, sin variables de entorno, sin el `argv` ejecutado —que vive en el
# catálogo— y sin la salida completa: solo un resumen acotado y ya redactado
# (ADR 0009). `CommandOutput` rechaza en su constructor todo lo que supere el
# límite o contenga rutas absolutas, así que estos campos no pueden traerlas.


class RunCommandRequest(BaseModel):
    """Petición de ejecución de un comando del catálogo.

    **El único dato que se acepta es un identificador de petición.** Ni el
    comando como cadena, ni argumentos extra, ni el directorio, ni variables de
    entorno: todo eso sale del catálogo, que es la fuente de verdad. El comando
    se elige por nombre en la URL, y ese nombre pertenece a un conjunto cerrado.

    `run_request_id` es obligatorio y da el identificador de la ejecución de
    comando: uno ya usado devuelve 409 y no vuelve a lanzar nada.

    `requested_by` tampoco se acepta: sale de la credencial autenticada.
    """

    run_request_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


class CommandRunResponse(BaseModel):
    run_id: str
    run_request_id: str
    execution_id: str
    workspace_id: str
    project_key: ProjectKey
    command_name: str
    status: CommandRunStatus
    exit_code: int | None
    timeout_seconds: int
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    requested_by: str
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool

    @classmethod
    def from_entity(cls, record: CommandRunRecord) -> CommandRunResponse:
        return cls(
            run_id=record.run_id.value,
            run_request_id=record.run_request_id,
            execution_id=record.execution_id,
            workspace_id=record.workspace_id.value,
            project_key=record.project_key,
            command_name=record.command_name.value,
            status=record.status,
            exit_code=record.exit_code,
            timeout_seconds=record.timeout_seconds,
            started_at=record.started_at,
            finished_at=record.finished_at,
            duration_ms=record.duration_ms,
            requested_by=record.requested_by,
            stdout=record.output.stdout,
            stderr=record.output.stderr,
            stdout_truncated=record.output.stdout_truncated,
            stderr_truncated=record.output.stderr_truncated,
        )


class CommandRunListResponse(BaseModel):
    command_runs: list[CommandRunResponse]


# --- Ejecuciones de agente -------------------------------------------------
#
# Sin la descripción de la tarea, sin el prompt, sin el `argv`, sin variables de
# entorno, sin rutas absolutas y sin el diff (ADR 0010). De la tarea solo salen
# el digest del prompt y su longitud; de los cambios, recuentos y rutas
# **relativas**, que `WorkspaceChanges` impone como invariante.


class RunAgentRequest(BaseModel):
    """Petición de ejecución de Claude Code sobre el workspace de una ejecución.

    Se acepta la `description` porque sin la tarea real el prompt no sirve de
    nada, pero **no se confía en ella**: el servidor recalcula el plan y exige
    que el digest de la descripción coincida con el que la ejecución guardó al
    crearse, y que la huella del plan coincida con la almacenada y con la
    enviada. Si algo no cuadra: 409, sin lanzar ningún proceso.

    No se aceptan ni el modelo, ni las herramientas, ni el plazo, ni rutas, ni
    argumentos: todo eso sale del catálogo, del dominio y de la configuración.

    `requested_by` tampoco se acepta: sale de la credencial autenticada.
    """

    agent_run_request_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    # El límite duro y la normalización viven en
    # `domain/services/agent_prompt.normalize_description`; aquí se acota antes
    # de llegar al dominio para no arrastrar un texto enorme por toda la pila.
    description: Annotated[str, StringConstraints(min_length=1, max_length=8_000)]
    plan_fingerprint: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
    ]
    project_hint: ProjectKey | None = None


class WorkspaceChangesResponse(BaseModel):
    """Qué tocó el agente. Recuentos y rutas relativas: nunca el diff."""

    files_modified: int
    files_created: int
    files_deleted: int
    lines_added: int
    lines_removed: int
    paths: list[str]
    paths_truncated: bool


class AgentRunResponse(BaseModel):
    agent_run_id: str
    agent_run_request_id: str
    execution_id: str
    workspace_id: str
    project_key: ProjectKey
    model: str
    status: AgentRunStatus
    exit_code: int | None
    timeout_seconds: int
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    requested_by: str
    # Del prompt solo esto. El texto no sale de aquí porque no se guarda.
    prompt_digest: str
    plan_fingerprint: str
    prompt_chars: int
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    changes: WorkspaceChangesResponse | None
    warnings: list[str]

    @classmethod
    def from_entity(cls, record: AgentRunRecord) -> AgentRunResponse:
        return cls(
            agent_run_id=record.agent_run_id.value,
            agent_run_request_id=record.agent_run_request_id,
            execution_id=record.execution_id,
            workspace_id=record.workspace_id.value,
            project_key=record.project_key,
            model=record.model,
            status=record.status,
            exit_code=record.exit_code,
            timeout_seconds=record.timeout_seconds,
            started_at=record.started_at,
            finished_at=record.finished_at,
            duration_ms=record.duration_ms,
            requested_by=record.requested_by,
            prompt_digest=record.prompt_digest,
            plan_fingerprint=record.plan_fingerprint,
            prompt_chars=record.prompt_chars,
            stdout=record.output.stdout,
            stderr=record.output.stderr,
            stdout_truncated=record.output.stdout_truncated,
            stderr_truncated=record.output.stderr_truncated,
            changes=(
                None
                if record.changes is None
                else WorkspaceChangesResponse(
                    files_modified=record.changes.files_modified,
                    files_created=record.changes.files_created,
                    files_deleted=record.changes.files_deleted,
                    lines_added=record.changes.lines_added,
                    lines_removed=record.changes.lines_removed,
                    paths=list(record.changes.paths),
                    paths_truncated=record.changes.paths_truncated,
                )
            ),
            warnings=list(record.warnings),
        )


class AgentRunListResponse(BaseModel):
    agent_runs: list[AgentRunResponse]


# --- Estado agregado de una ejecución en segundo plano ----------------------
#
# Combina ExecutionRecord + AgentRunRecord + Delivery en una única fase, para
# que la interfaz no tenga que repetir esa lógica. Mismas garantías que el
# resto: sin rutas, sin secretos, sin el diff.


class RunStatusResponse(BaseModel):
    execution_id: str
    phase: str
    agent_run_id: str | None
    agent_run_status: str | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    exit_code: int | None
    changes: WorkspaceChangesResponse | None
    pull_request: PullRequestResponse | None
    error: str | None
    warnings: list[str]

    @classmethod
    def from_entity(cls, status: RunStatus) -> RunStatusResponse:
        return cls(
            execution_id=status.execution_id,
            phase=status.phase.value,
            agent_run_id=status.agent_run_id,
            agent_run_status=status.agent_run_status,
            started_at=status.started_at,
            finished_at=status.finished_at,
            duration_ms=status.duration_ms,
            exit_code=status.exit_code,
            changes=(
                None
                if status.changes is None
                else WorkspaceChangesResponse(
                    files_modified=status.changes.files_modified,
                    files_created=status.changes.files_created,
                    files_deleted=status.changes.files_deleted,
                    lines_added=status.changes.lines_added,
                    lines_removed=status.changes.lines_removed,
                    paths=list(status.changes.paths),
                    paths_truncated=status.changes.paths_truncated,
                )
            ),
            pull_request=(
                None
                if status.pull_request is None
                else PullRequestResponse.from_entity(status.pull_request)
            ),
            error=status.error,
            warnings=list(status.warnings),
        )


# --- Entrega / Pull Request ------------------------------------------------
#
# La entrega es síncrona (ADR 0011): la respuesta describe el desenlace de las
# tres fases y, si se abrió, el Pull Request. Sin rutas, sin stderr de git, sin
# el diff: el mensaje de commit se genera de forma determinista y `detail` es
# siempre un mensaje nuestro. El enlace del Pull Request sí se expone —es su
# razón de ser— y lo devuelve la forja, no el cliente.


class PullRequestResponse(BaseModel):
    number: int
    url: str
    title: str
    branch: str

    @classmethod
    def from_entity(cls, pr: PullRequest) -> PullRequestResponse:
        return cls(number=pr.number, url=pr.url, title=pr.title, branch=pr.branch)


class DeliveryPhaseResponse(BaseModel):
    name: DeliveryPhaseName
    status: DeliveryPhaseStatus
    detail: str | None


class DeliveryResponse(BaseModel):
    execution_id: str
    project_key: ProjectKey
    branch: str
    base_branch: str
    status: DeliveryStatus
    phases: list[DeliveryPhaseResponse]
    commit_message: str
    started_at: datetime
    finished_at: datetime
    pull_request: PullRequestResponse | None
    warnings: list[str]

    @classmethod
    def from_entity(cls, delivery: Delivery) -> DeliveryResponse:
        return cls(
            execution_id=delivery.execution_id,
            project_key=delivery.project_key,
            branch=delivery.branch,
            base_branch=delivery.base_branch,
            status=delivery.status,
            phases=[
                DeliveryPhaseResponse(name=phase.name, status=phase.status, detail=phase.detail)
                for phase in delivery.phases
            ],
            commit_message=delivery.commit_message,
            started_at=delivery.started_at,
            finished_at=delivery.finished_at,
            pull_request=(
                None
                if delivery.pull_request is None
                else PullRequestResponse.from_entity(delivery.pull_request)
            ),
            warnings=list(delivery.warnings),
        )


# --- Revisor automático de Pull Requests (IA) -------------------------------
#
# Sin el diff, sin la lista de archivos cambiados y sin el prompt que se le
# pidió al modelo: igual que el registro que lo respalda, solo se expone el
# veredicto estructurado (ver `domain/entities/pr_review.py`).


class PullRequestReviewResponse(BaseModel):
    execution_id: str
    pull_request_number: int
    pull_request_url: str
    model: str
    verdict: PullRequestReviewVerdict
    summary: str
    risks: list[str]
    recommended_tests: list[str]
    created_at: datetime

    @classmethod
    def from_entity(cls, review: PullRequestReview) -> PullRequestReviewResponse:
        return cls(
            execution_id=review.execution_id,
            pull_request_number=review.pull_request_number,
            pull_request_url=review.pull_request_url,
            model=review.model,
            verdict=review.verdict,
            summary=review.summary,
            risks=list(review.risks),
            recommended_tests=list(review.recommended_tests),
            created_at=review.created_at,
        )


# --- Proveedores de IA (administración) ------------------------------------
#
# NUNCA hay un campo de credencial en un schema de RESPUESTA: `has_credential`
# y `credential_updated_at` son lo único que la interfaz puede saber sobre
# ella. `SetAIProviderCredentialRequest.secret` es el único schema de ENTRADA
# que acepta un secreto, y ningún log ni excepción de la capa API lo toca.


class ProviderConnectionTestResultResponse(BaseModel):
    tested_at: datetime
    tested_by: str
    success: bool
    detail: str

    @classmethod
    def from_entity(
        cls, result: ProviderConnectionTestResult
    ) -> ProviderConnectionTestResultResponse:
        return cls(
            tested_at=result.tested_at,
            tested_by=result.tested_by,
            success=result.success,
            detail=result.detail,
        )


class AIProviderResponse(BaseModel):
    provider_id: AIProviderId
    enabled: bool
    display_name: str
    base_url: str | None
    default_model: str | None
    default_voice_id: str | None
    default_voice_model: str | None
    timeout_seconds: int
    max_retries: int
    has_credential: bool
    credential_updated_at: datetime | None
    # Pista NO sensible: los últimos caracteres de la credencial guardada. Nunca
    # el valor completo (ver la nota de arriba). `None` si no hay credencial.
    credential_hint: str | None
    is_configured: bool
    # Metadatos del catálogo: lo que la interfaz necesita para decidir qué
    # campos mostrar, sin tener que duplicar el catálogo en el frontend.
    requires_base_url: bool
    supports_voice_settings: bool
    last_test: ProviderConnectionTestResultResponse | None
    updated_at: datetime
    updated_by: str

    @classmethod
    def from_entity(cls, settings: AIProviderSettings) -> AIProviderResponse:
        definition = get_definition(settings.provider_id)
        return cls(
            provider_id=settings.provider_id,
            enabled=settings.enabled,
            display_name=settings.display_name,
            base_url=settings.base_url,
            default_model=settings.default_model,
            default_voice_id=settings.default_voice_id,
            default_voice_model=settings.default_voice_model,
            timeout_seconds=settings.timeout_seconds,
            max_retries=settings.max_retries,
            has_credential=settings.has_credential,
            credential_updated_at=settings.credential_updated_at,
            credential_hint=settings.credential_hint,
            is_configured=settings.is_configured,
            requires_base_url=definition.requires_base_url,
            supports_voice_settings=definition.supports_voice_settings,
            last_test=(
                None
                if settings.last_test is None
                else ProviderConnectionTestResultResponse.from_entity(settings.last_test)
            ),
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
        )


class AIProviderListResponse(BaseModel):
    providers: list[AIProviderResponse]


class UpdateAIProviderSettingsRequest(BaseModel):
    enabled: bool = False
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    default_model: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None
    ) = None
    default_voice_id: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None
    ) = None
    default_voice_model: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None
    ) = None
    timeout_seconds: int = 30
    max_retries: int = 2

    @field_validator("timeout_seconds")
    @classmethod
    def _timeout_in_range(cls, value: int) -> int:
        if not (MIN_TIMEOUT_SECONDS <= value <= MAX_TIMEOUT_SECONDS):
            raise ValueError(
                "El timeout debe estar entre "
                f"{MIN_TIMEOUT_SECONDS} y {MAX_TIMEOUT_SECONDS} segundos."
            )
        return value

    @field_validator("max_retries")
    @classmethod
    def _retries_in_range(cls, value: int) -> int:
        if not (MIN_RETRIES <= value <= MAX_RETRIES):
            raise ValueError(f"Los reintentos deben estar entre {MIN_RETRIES} y {MAX_RETRIES}.")
        return value


class SetAIProviderCredentialRequest(BaseModel):
    """Guarda o rota la credencial. `secret` nunca se registra ni se devuelve:
    en cuanto se cifra y se guarda, esta petición deja de existir para el
    resto del sistema."""

    secret: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

    def __repr__(self) -> str:  # pragma: no cover - defensa adicional
        return "SetAIProviderCredentialRequest(secret='<redactado>')"


# --- Pipeline del ciclo de vida completo (ADR 0014) ------------------------
#
# El pipeline corre en segundo plano: el POST devuelve el registro en `running` y
# las fases se consultan por GET. La respuesta lleva el estado de cada fase con
# sus marcas de tiempo y la salida tipada de las que la producen (hallazgos de
# seguridad, verificaciones, informe del revisor y Pull Request). Nunca lleva el
# diff, ni el prompt, ni rutas absolutas.


class RunPipelineRequest(BaseModel):
    """Petición de lanzamiento del pipeline sobre una ejecución preparada.

    Igual que `RunAgentRequest`, se acepta la `description` para construir el
    prompt del developer, pero **no se confía en ella**: el servidor recalcula el
    plan y exige que el digest y la huella coincidan con los de la ejecución. No
    hace falta un identificador de petición: el pipeline es único por ejecución.

    `requested_by` sale de la credencial autenticada, no del cuerpo.
    """

    description: Annotated[str, StringConstraints(min_length=1, max_length=8_000)]
    plan_fingerprint: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
    ]
    project_hint: ProjectKey | None = None


class DesignChangesRequest(RunPipelineRequest):
    """Petición de cambios sobre el mockup (ADR 0019): añade el feedback libre.

    Comparte con `RunPipelineRequest` la descripción y la huella —el servidor
    vuelve a atarlas a la ejecución— y suma el texto de cambios que el diseñador
    usará para iterar.
    """

    feedback: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]


class PipelinePhaseResponse(BaseModel):
    name: PipelinePhaseName
    status: PipelinePhaseStatus
    detail: str | None
    started_at: datetime | None
    finished_at: datetime | None


class SecurityFindingResponse(BaseModel):
    kind: str
    detail: str


class SecurityOutcomeResponse(BaseModel):
    decision: str
    findings: list[SecurityFindingResponse]


class VerificationResponse(BaseModel):
    name: str
    status: str
    exit_code: int | None


class ReportArtifactResponse(BaseModel):
    path: str
    markdown: str


class RepairRoundResponse(BaseModel):
    """Una ronda de corrección automática y su salida tipada (ADR 0015)."""

    attempt: int
    phases: list[PipelinePhaseResponse]
    developer_agent_run_id: str | None
    security: SecurityOutcomeResponse | None
    verifications: list[VerificationResponse]
    changes: WorkspaceChangesResponse | None


class ResearchChangesRequest(RunPipelineRequest):
    """Petición de "pedir más" sobre el informe (ADR 0020): añade el texto libre.

    Mismo criterio que `DesignChangesRequest`: la descripción y la huella se
    vuelven a atar a la ejecución, y el feedback alimenta la ronda nueva.
    """

    feedback: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]


class ResearchFindingResponse(BaseModel):
    """Un hallazgo del informe de investigación (ADR 0020), ya saneado."""

    claim: str
    relevance: str
    source_url: str | None


class DiscardedReferenceResponse(BaseModel):
    reference: str
    reason: str


class ResearchReportResponse(BaseModel):
    """El informe estructurado de una ronda de investigación (ADR 0020)."""

    findings: list[ResearchFindingResponse]
    recommendations: list[str]
    risks: list[str]
    discarded: list[DiscardedReferenceResponse]
    used_web_search: bool
    queries_used: int
    limitations: str | None


class ResearchRoundResponse(BaseModel):
    round: int
    report: ResearchReportResponse
    feedback: str | None
    created_at: datetime | None


class ResearchPhaseResponse(BaseModel):
    """La fase de investigación de una tarea, con sus rondas (ADR 0020)."""

    status: ResearchStatus
    approved_round: int | None
    started_at: datetime | None
    finished_at: datetime | None
    rounds: list[ResearchRoundResponse]


class DesignRoundResponse(BaseModel):
    """Una ronda de la fase de diseño y su mockup (ADR 0019).

    `mockup_html` viene ya validado por `mockup_safety`; aun así el frontend lo
    renderiza SIEMPRE en un iframe con sandbox estricto (sin scripts).
    """

    round: int
    mockup_html: str
    notes: str
    feedback: str | None
    created_at: datetime | None


class DesignPhaseResponse(BaseModel):
    """La fase de diseño de una tarea visual, con sus rondas (ADR 0019)."""

    status: DesignStatus
    approved_round: int | None
    started_at: datetime | None
    finished_at: datetime | None
    rounds: list[DesignRoundResponse]


class PipelineResponse(BaseModel):
    execution_id: str
    project_key: ProjectKey
    branch: str
    status: PipelineStatus
    phases: list[PipelinePhaseResponse]
    started_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    requested_by: str
    failure_reason: str | None
    developer_agent_run_id: str | None
    security: SecurityOutcomeResponse | None
    verifications: list[VerificationResponse]
    changes: WorkspaceChangesResponse | None
    report: ReportArtifactResponse | None
    pull_request: PullRequestResponse | None
    warnings: list[str]
    repairs: list[RepairRoundResponse]
    resolved_attempt: int | None
    budget_usd: float
    design: DesignPhaseResponse | None
    research: ResearchPhaseResponse | None

    @classmethod
    def from_entity(cls, record: PipelineRun) -> PipelineResponse:
        return cls(
            execution_id=record.execution_id,
            project_key=record.project_key,
            branch=record.branch,
            status=record.status,
            phases=[_phase_response(phase) for phase in record.phases],
            started_at=record.started_at,
            updated_at=record.updated_at,
            finished_at=record.finished_at,
            requested_by=record.requested_by,
            failure_reason=record.failure_reason,
            developer_agent_run_id=record.developer_agent_run_id,
            security=_security_response(record.security),
            verifications=_verifications_response(record.verifications),
            changes=_changes_response(record.changes),
            report=(
                None
                if record.report is None
                else ReportArtifactResponse(
                    path=record.report.path, markdown=record.report.markdown
                )
            ),
            pull_request=(
                None
                if record.pull_request is None
                else PullRequestResponse.from_entity(record.pull_request)
            ),
            warnings=list(record.warnings),
            repairs=[
                RepairRoundResponse(
                    attempt=ronda.attempt,
                    phases=[_phase_response(phase) for phase in ronda.phases],
                    developer_agent_run_id=ronda.developer_agent_run_id,
                    security=_security_response(ronda.security),
                    verifications=_verifications_response(ronda.verifications),
                    changes=_changes_response(ronda.changes),
                )
                for ronda in record.repairs
            ],
            resolved_attempt=record.resolved_attempt,
            budget_usd=record.budget_usd,
            design=_design_response(record.design),
            research=_research_response(record.research),
        )


def _research_response(research: ResearchPhase | None) -> ResearchPhaseResponse | None:
    if research is None:
        return None
    return ResearchPhaseResponse(
        status=research.status,
        approved_round=research.approved_round,
        started_at=research.started_at,
        finished_at=research.finished_at,
        rounds=[
            ResearchRoundResponse(
                round=r.round,
                report=ResearchReportResponse(
                    findings=[
                        ResearchFindingResponse(
                            claim=f.claim, relevance=f.relevance, source_url=f.source_url
                        )
                        for f in r.report.findings
                    ],
                    recommendations=list(r.report.recommendations),
                    risks=list(r.report.risks),
                    discarded=[
                        DiscardedReferenceResponse(reference=d.reference, reason=d.reason)
                        for d in r.report.discarded
                    ],
                    used_web_search=r.report.used_web_search,
                    queries_used=r.report.queries_used,
                    limitations=r.report.limitations,
                ),
                feedback=r.feedback,
                created_at=r.created_at,
            )
            for r in research.rounds
        ],
    )


def _design_response(design: DesignPhase | None) -> DesignPhaseResponse | None:
    if design is None:
        return None
    return DesignPhaseResponse(
        status=design.status,
        approved_round=design.approved_round,
        started_at=design.started_at,
        finished_at=design.finished_at,
        rounds=[
            DesignRoundResponse(
                round=r.round,
                mockup_html=r.mockup_html,
                notes=r.notes,
                feedback=r.feedback,
                created_at=r.created_at,
            )
            for r in design.rounds
        ],
    )


def _phase_response(phase: PipelinePhaseResult) -> PipelinePhaseResponse:
    return PipelinePhaseResponse(
        name=phase.name,
        status=phase.status,
        detail=phase.detail,
        started_at=phase.started_at,
        finished_at=phase.finished_at,
    )


def _security_response(security: SecurityOutcome | None) -> SecurityOutcomeResponse | None:
    if security is None:
        return None
    return SecurityOutcomeResponse(
        decision=security.decision,
        findings=[SecurityFindingResponse(kind=f.kind, detail=f.detail) for f in security.findings],
    )


def _verifications_response(
    verifications: tuple[VerificationRecord, ...],
) -> list[VerificationResponse]:
    return [
        VerificationResponse(name=v.name, status=v.status, exit_code=v.exit_code)
        for v in verifications
    ]


def _changes_response(changes: WorkspaceChanges | None) -> WorkspaceChangesResponse | None:
    if changes is None:
        return None
    return WorkspaceChangesResponse(
        files_modified=changes.files_modified,
        files_created=changes.files_created,
        files_deleted=changes.files_deleted,
        lines_added=changes.lines_added,
        lines_removed=changes.lines_removed,
        paths=list(changes.paths),
        paths_truncated=changes.paths_truncated,
    )


# --- Aprobación de un clic y autodespliegue (ADR 0017) ----------------------


class RejectDeliveryRequest(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class DeliveryDecisionResponse(BaseModel):
    execution_id: str
    execution_status: str
    outcome: str
    deploy_id: str | None

    @classmethod
    def from_decision(cls, decision: DeliveryDecision) -> DeliveryDecisionResponse:
        return cls(
            execution_id=decision.execution.execution_id.value,
            execution_status=decision.execution.status.value,
            outcome=decision.outcome.value,
            deploy_id=decision.deploy_id,
        )


class DeployPhaseResponse(BaseModel):
    name: DeployPhaseName
    status: DeployPhaseStatus
    detail: str | None
    started_at: datetime | None
    finished_at: datetime | None


class DeployRunResponse(BaseModel):
    deploy_id: str
    status: DeployStatus
    trigger: str
    triggered_by: str
    execution_id: str | None
    from_commit: str | None
    to_commit: str | None
    started_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    failure_reason: str | None
    rolled_back: bool
    log: list[str]
    phases: list[DeployPhaseResponse]

    @classmethod
    def from_entity(cls, record: DeployRun) -> DeployRunResponse:
        return cls(
            deploy_id=record.deploy_id,
            status=record.status,
            trigger=record.trigger.value,
            triggered_by=record.triggered_by,
            execution_id=record.execution_id,
            from_commit=record.from_commit,
            to_commit=record.to_commit,
            started_at=record.started_at,
            updated_at=record.updated_at,
            finished_at=record.finished_at,
            failure_reason=record.failure_reason,
            rolled_back=record.rolled_back,
            log=list(record.log),
            phases=[
                DeployPhaseResponse(
                    name=p.name,
                    status=p.status,
                    detail=p.detail,
                    started_at=p.started_at,
                    finished_at=p.finished_at,
                )
                for p in record.phases
            ],
        )


# --- Plantilla de equipo editable (ADR 0018) --------------------------------


class TeamMemberResponse(BaseModel):
    """Un rol de la plantilla, tal y como está cargado ahora mismo. Nunca lleva
    credenciales (el catálogo no las conoce) ni el prompt de sistema."""

    role: AgentRole
    name: str
    description: str
    provider: str
    model: str
    # "llm_provider" | "claude_code_adapter": la interfaz lo usa para explicar si
    # el proveedor se resuelve de verdad o es informativo.
    execution: str
    # True cuando el proveedor del rol no puede cambiarse (developer).
    provider_locked: bool

    @classmethod
    def from_entity(cls, member: TeamMember) -> TeamMemberResponse:
        return cls(
            role=member.role,
            name=member.name,
            description=member.description,
            provider=member.provider,
            model=member.model,
            execution=member.execution,
            provider_locked=member.provider_locked,
        )


class TeamListResponse(BaseModel):
    roles: list[TeamMemberResponse]


class UpdateTeamMemberRequest(BaseModel):
    """Reasignación de un rol: proveedor y modelo. Ambos obligatorios; el dominio
    impone las reglas duras (developer con proveedor fijo, proveedor activo con
    credencial)."""

    provider: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ModelResponse(BaseModel):
    id: str
    display_name: str | None = None


class ProviderModelsResponse(BaseModel):
    """Modelos que ofrece un proveedor. `available=False` cuando no se pudo
    listar (el frontend cae a texto libre). Nunca lleva la credencial."""

    available: bool
    models: list[ModelResponse]

    @classmethod
    def from_view(cls, view: ProviderModelsView) -> ProviderModelsResponse:
        return cls(
            available=view.available,
            models=[ModelResponse(id=m.id, display_name=m.display_name) for m in view.models],
        )
