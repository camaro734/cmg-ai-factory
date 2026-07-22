"""Aprobación de un clic y disparo del autodespliegue (ADR 0017).

Tres casos de uso, todos de administración:

- `ApproveDelivery`: sobre una ejecución `awaiting_approval` con Pull Request
  abierto, fusiona el PR (la fábrica ejecuta el clic de la persona, no decide por
  ella) y, si el proyecto es la propia fábrica, encadena el autodespliegue.
- `RejectDelivery`: cierra el Pull Request con el motivo como comentario y marca
  la ejecución rechazada.
- `StartDeploy`: un administrador dispara el autodespliegue de `main` a mano.

Todo queda en el audit log de gobernanza (ADR 0016). Ninguno de los tres lanza el
despliegue dentro de este proceso: `DeployTrigger` arranca un proceso aparte, que
es quien reinicia el backend (ADR 0017).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.entities.deploy import (
    DeployRun,
    DeployStatus,
    DeployTriggerKind,
)
from app.domain.entities.execution import ExecutionId, ExecutionRecord, ExecutionStatus
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.ports.deploy_ports import DeployTrigger
from app.domain.ports.deploy_registry import DeployRegistry
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.ports.git_provider import GitProvider
from app.domain.ports.git_publisher import GitPublishError
from app.domain.ports.governance_audit_log import (
    GovernanceAction,
    GovernanceAuditEntry,
    GovernanceAuditLog,
)
from app.domain.ports.pipeline_registry import PipelineRegistry
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.services import deploy_rules, execution_rules

logger = get_logger(__name__)

EXECUTION_NOT_FOUND = "No existe la ejecución solicitada."
NOT_AWAITING = "La ejecución no está esperando aprobación: no se puede aprobar ni rechazar."
NO_PULL_REQUEST = "La ejecución no tiene un Pull Request abierto que fusionar o cerrar."
PROJECT_GONE = "El proyecto de la ejecución ya no está en el catálogo."
MERGE_MESSAGE = "El cambio se ha fusionado."
REJECT_MESSAGE = "El cambio se ha rechazado y el Pull Request se ha cerrado."


class DeliveryOutcome(StrEnum):
    MERGED = "merged"
    DEPLOYING = "deploying"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class DeliveryDecision:
    execution: ExecutionRecord
    outcome: DeliveryOutcome
    deploy_id: str | None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class _DeployLauncher:
    """Crea el registro del despliegue y lo dispara en un proceso aparte."""

    def __init__(
        self, deploys: DeployRegistry, trigger: DeployTrigger, now: Callable[[], datetime]
    ) -> None:
        self._deploys = deploys
        self._trigger = trigger
        self._now = now  # Callable[[], datetime]

    def launch(
        self, *, triggered_by: str, execution_id: str | None, kind: DeployTriggerKind
    ) -> DeployRun:
        ahora: datetime = self._now()
        record = DeployRun(
            deploy_id=f"deploy--{uuid.uuid4().hex[:16]}",
            status=DeployStatus.RUNNING,
            trigger=kind,
            triggered_by=triggered_by,
            execution_id=execution_id,
            phases=deploy_rules.initial_phases(),
            started_at=ahora,
            updated_at=ahora,
        )
        self._deploys.save_new(record)
        # El registro nace ANTES de disparar: si el arranque del proceso falla, el
        # registro queda como fallido consultable, no como un despliegue fantasma.
        try:
            self._trigger.trigger(record.deploy_id)
        except Exception:
            fallado = replace(
                record,
                status=DeployStatus.FAILED,
                failure_reason="No se pudo arrancar el proceso de despliegue.",
                finished_at=ahora,
                updated_at=ahora,
            )
            self._deploys.update(fallado)
            logger.exception("despliegue_no_arrancado", deploy_id=record.deploy_id)
            raise ConflictError("No se ha podido arrancar el despliegue.") from None
        logger.info("despliegue_disparado", deploy_id=record.deploy_id, kind=kind.value)
        return record


class ApproveDelivery:
    def __init__(
        self,
        executions: ExecutionRegistry,
        pipelines: PipelineRegistry,
        catalog: ProjectCatalog,
        provider: GitProvider,
        audit: GovernanceAuditLog,
        deploys: DeployRegistry,
        trigger: DeployTrigger,
        now: Callable[[], datetime],
        *,
        merge_method: str,
    ) -> None:
        self._executions = executions
        self._pipelines = pipelines
        self._catalog = catalog
        self._provider = provider
        self._audit = audit
        self._launcher = _DeployLauncher(deploys, trigger, now)
        self._now = now
        self._merge_method = merge_method

    async def execute(self, execution_id: str, *, approved_by: str) -> DeliveryDecision:
        execution = _load(self._executions, execution_id)
        if execution.status is not ExecutionStatus.AWAITING_APPROVAL:
            raise ConflictError(NOT_AWAITING)

        pipeline = self._pipelines.get(execution.execution_id.value)
        if pipeline is None or pipeline.pull_request is None:
            raise ConflictError(NO_PULL_REQUEST)

        project = self._catalog.get(execution.project_key)
        if project is None:
            raise ConflictError(PROJECT_GONE)

        try:
            await self._provider.merge_pull_request(
                project.repository,
                number=pipeline.pull_request.number,
                method=self._merge_method,
            )
        except GitPublishError as exc:
            raise ConflictError(str(exc)) from exc

        self._record(execution, GovernanceAction.DELIVERY_APPROVED, approved_by, "merged")

        # Solo la propia fábrica se autodespliega (ADR 0017): los demás proyectos
        # se despliegan por su cuenta, fuera de alcance.
        if execution.project_key is ProjectKey.FACTORY:
            deploy = self._launcher.launch(
                triggered_by=approved_by,
                execution_id=execution.execution_id.value,
                kind=DeployTriggerKind.APPROVAL,
            )
            self._record(execution, GovernanceAction.DEPLOY_STARTED, approved_by, "deploying")
            actualizada = _transition(
                self._executions, execution, ExecutionStatus.DEPLOYING, self._now
            )
            return DeliveryDecision(actualizada, DeliveryOutcome.DEPLOYING, deploy.deploy_id)

        actualizada = _transition(self._executions, execution, ExecutionStatus.MERGED, self._now)
        return DeliveryDecision(actualizada, DeliveryOutcome.MERGED, None)

    def _record(
        self, execution: ExecutionRecord, action: GovernanceAction, actor: str, outcome: str
    ) -> None:
        self._audit.record(
            GovernanceAuditEntry(
                occurred_at=self._now(),
                actor=actor,
                action=action,
                description_digest=_digest(execution.execution_id.value),
                classification_rule=f"Entrega de la ejecución {execution.execution_id.value}",
                block_category=None,
                options_offered=(),
                chosen_option=None,
                outcome=outcome,
            )
        )


class RejectDelivery:
    def __init__(
        self,
        executions: ExecutionRegistry,
        pipelines: PipelineRegistry,
        catalog: ProjectCatalog,
        provider: GitProvider,
        audit: GovernanceAuditLog,
        now: Callable[[], datetime],
    ) -> None:
        self._executions = executions
        self._pipelines = pipelines
        self._catalog = catalog
        self._provider = provider
        self._audit = audit
        self._now = now

    async def execute(self, execution_id: str, *, reason: str, rejected_by: str) -> ExecutionRecord:
        motivo = reason.strip()
        if not motivo:
            raise DomainValidationError("Rechazar exige un motivo escrito.")

        execution = _load(self._executions, execution_id)
        if execution.status is not ExecutionStatus.AWAITING_APPROVAL:
            raise ConflictError(NOT_AWAITING)

        pipeline = self._pipelines.get(execution.execution_id.value)
        if pipeline is None or pipeline.pull_request is None:
            raise ConflictError(NO_PULL_REQUEST)

        project = self._catalog.get(execution.project_key)
        if project is None:
            raise ConflictError(PROJECT_GONE)

        try:
            await self._provider.close_pull_request(
                project.repository, number=pipeline.pull_request.number, comment=motivo
            )
        except GitPublishError as exc:
            raise ConflictError(str(exc)) from exc

        self._audit.record(
            GovernanceAuditEntry(
                occurred_at=self._now(),
                actor=rejected_by,
                action=GovernanceAction.DELIVERY_REJECTED,
                description_digest=_digest(execution.execution_id.value),
                classification_rule=f"Rechazo de la ejecución {execution.execution_id.value}",
                block_category=None,
                options_offered=(),
                chosen_option=None,
                outcome="rejected",
            )
        )
        return _transition(
            self._executions, execution, ExecutionStatus.REJECTED, self._now, reason=motivo
        )


class StartDeploy:
    """Un administrador despliega `main` a mano ('Desplegar main ahora')."""

    def __init__(
        self,
        deploys: DeployRegistry,
        trigger: DeployTrigger,
        audit: GovernanceAuditLog,
        now: Callable[[], datetime],
    ) -> None:
        self._launcher = _DeployLauncher(deploys, trigger, now)
        self._audit = audit
        self._now = now

    def execute(self, *, triggered_by: str) -> DeployRun:
        deploy = self._launcher.launch(
            triggered_by=triggered_by, execution_id=None, kind=DeployTriggerKind.MANUAL
        )
        self._audit.record(
            GovernanceAuditEntry(
                occurred_at=self._now(),
                actor=triggered_by,
                action=GovernanceAction.DEPLOY_STARTED,
                description_digest=_digest(deploy.deploy_id),
                classification_rule="Despliegue manual de main",
                block_category=None,
                options_offered=(),
                chosen_option=None,
                outcome="deploying",
            )
        )
        return deploy


def _load(executions: ExecutionRegistry, execution_id: str) -> ExecutionRecord:
    try:
        identificador = ExecutionId(execution_id)
    except DomainValidationError as exc:
        raise NotFoundError(EXECUTION_NOT_FOUND) from exc
    record = executions.get(identificador)
    if record is None:
        raise NotFoundError(EXECUTION_NOT_FOUND)
    return record


def _transition(
    executions: ExecutionRegistry,
    execution: ExecutionRecord,
    destino: ExecutionStatus,
    now: Callable[[], datetime],
    *,
    reason: str | None = None,
) -> ExecutionRecord:
    if not execution_rules.can_transition(execution.status, destino):
        raise ConflictError(f"No se puede pasar de '{execution.status.value}' a '{destino.value}'.")
    actualizada = replace(
        execution,
        status=destino,
        failure_reason=reason if reason is not None else execution.failure_reason,
        updated_at=now(),
    )
    executions.update(actualizada)
    return actualizada
