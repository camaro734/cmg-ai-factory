"""Ejecución de la entrega del pipeline (commit, push, Pull Request), fuera de él.

Fase 3 del troceo de `RunPipeline`, con la plantilla de las fases 1 y 2: este
colaborador concentra lo que la entrega necesita — el publicador git, el
proveedor de la forja y el interruptor `delivery_enabled` — y produce un
**resultado puro**: omitida, fallida o completada con su Pull Request. La
orquestación (fases del registro, detención del pipeline) sigue en el pipeline.

Los límites del ADR 0011 no cambian: solo ramas `ai/*`, nunca la rama base,
sin aprobación humana no hay entrega, y con la entrega desactivada el pipeline
termina en `awaiting_approval` sin ningún efecto externo.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.entities.agent_run import AgentRunRecord
from app.domain.entities.execution import ExecutionRecord
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.workspace import WorkspaceRecord
from app.domain.ports.git_provider import GitProvider, PullRequest
from app.domain.ports.git_publisher import GitPublisher, GitPublishError, is_publishable_branch
from app.domain.services import delivery_rules

DELIVERY_APPROVAL_MISSING = (
    "La entrega exige aprobación humana previa que aún no consta; el pipeline se detiene."
)
DELIVERY_FAILED = "La entrega falló. No se ha fusionado nada."
DELIVERY_DISABLED_DETAIL = "La entrega no está activada en esta instancia."


class PipelineDeliveryResultKind(StrEnum):
    SKIPPED = "skipped"
    FAILED = "failed"
    SUCCEEDED = "succeeded"


@dataclass(frozen=True, slots=True)
class PipelineDeliveryResult:
    """Lo que pasó en la entrega, sin efectos: el pipeline decide qué hacer.

    `detail` es el texto de la fase en el registro; `reason` solo acompaña al
    fallo (el motivo con el que se detiene el pipeline); `pull_request` solo al
    éxito.
    """

    kind: PipelineDeliveryResultKind
    detail: str | None = None
    reason: str | None = None
    pull_request: PullRequest | None = None


class PipelineDeliveryRunner:
    def __init__(self, publisher: GitPublisher, provider: GitProvider, *, enabled: bool) -> None:
        self._publisher = publisher
        self._provider = provider
        self._enabled = enabled

    async def deliver(
        self,
        execution: ExecutionRecord,
        project: ProjectMetadata,
        workspace: WorkspaceRecord,
        developer_run: AgentRunRecord,
    ) -> PipelineDeliveryResult:
        if not self._enabled:
            # Sin entrega activada, ningún efecto externo (ni commit, ni push,
            # ni Pull Request).
            return PipelineDeliveryResult(
                kind=PipelineDeliveryResultKind.SKIPPED, detail=DELIVERY_DISABLED_DETAIL
            )

        if not delivery_rules.approval_satisfied(execution):
            return PipelineDeliveryResult(
                kind=PipelineDeliveryResultKind.FAILED,
                detail=DELIVERY_APPROVAL_MISSING,
                reason=DELIVERY_APPROVAL_MISSING,
            )

        rama = execution.branch.value
        base = project.default_branch
        if not is_publishable_branch(rama) or rama == base:
            return PipelineDeliveryResult(
                kind=PipelineDeliveryResultKind.FAILED,
                detail=DELIVERY_FAILED,
                reason=DELIVERY_FAILED,
            )

        try:
            self._publisher.commit_all(
                workspace_path=workspace.path,
                branch=rama,
                message=delivery_rules.build_commit_message(execution),
            )
            self._publisher.push_branch(repository=project.local_path, branch=rama)
            pull_request = await self._provider.open_pull_request(
                project.repository,
                branch=rama,
                base=base,
                title=delivery_rules.build_pull_request_title(execution),
                body=delivery_rules.build_pull_request_body(execution, developer_run),
            )
        except GitPublishError as exc:
            return PipelineDeliveryResult(
                kind=PipelineDeliveryResultKind.FAILED,
                detail=str(exc),
                reason=DELIVERY_FAILED,
            )

        return PipelineDeliveryResult(
            kind=PipelineDeliveryResultKind.SUCCEEDED, pull_request=pull_request
        )
