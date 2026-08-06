"""Registro de ejecuciones en PostgreSQL (ADR 0012).

Adaptador alternativo a `JsonExecutionRegistry`, con el **mismo contrato**:

- `save_new` es **exclusivo**: dos peticiones simultáneas con el mismo
  `execution_id` no pueden crear las dos. Lo arbitra la clave primaria de la
  tabla (una `IntegrityError` de clave duplicada), igual que el `O_EXCL` del
  adaptador JSON lo arbitraba en el sistema de ficheros — no una comprobación
  previa que otra petición pueda adelantar.
- `update` reemplaza un registro de forma atómica (una transacción).
- `get`/`list_all` descartan un registro que no se pueda reconstruir como
  entidad válida —igual que el JSON descarta un fichero ilegible o inválido—:
  no saber es un dato, no un 500.

Las entidades del dominio NO cambian: aquí se traducen a filas y de vuelta.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError
from app.domain.ports.execution_registry import (
    ExecutionAlreadyExistsError,
    ExecutionRegistry,
)
from app.infrastructure.db.models import RECORD_VERSION, ExecutionModel
from app.infrastructure.db.timestamps import aware, aware_or_none

logger = get_logger(__name__)


class PostgresExecutionRegistry(ExecutionRegistry):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def save_new(self, record: ExecutionRecord) -> None:
        with self._session_factory() as session:
            session.add(_to_model(record))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                # La clave primaria duplicada es la garantía de unicidad, igual
                # que el O_EXCL del adaptador JSON.
                raise ExecutionAlreadyExistsError(record.execution_id.value) from exc

    def update(self, record: ExecutionRecord) -> None:
        with self._session_factory() as session:
            # merge = upsert por clave primaria, dentro de una sola transacción:
            # el mismo efecto que el `os.replace` atómico del adaptador JSON.
            session.merge(_to_model(record))
            session.commit()

    def get(self, execution_id: ExecutionId) -> ExecutionRecord | None:
        with self._session_factory() as session:
            model = session.get(ExecutionModel, execution_id.value)
            return _to_entity(model) if model is not None else None

    def list_all(self) -> tuple[ExecutionRecord, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(ExecutionModel).order_by(ExecutionModel.execution_id)
            ).all()
            registros = [_to_entity(model) for model in models]
            return tuple(registro for registro in registros if registro is not None)


# --- Traducción dominio <-> ORM --------------------------------------------


def _to_model(record: ExecutionRecord) -> ExecutionModel:
    return ExecutionModel(
        execution_id=record.execution_id.value,
        work_request_id=record.work_request_id,
        project_key=record.project_key.value,
        agent=record.agent.value,
        risk=record.risk.value,
        requires_human_approval=record.requires_human_approval,
        steps=[{"order": step.order, "kind": step.kind.value} for step in record.steps],
        step_count=record.step_count,
        plan_fingerprint=record.plan_fingerprint,
        description_digest=record.description_digest,
        branch=record.branch.value,
        status=record.status.value,
        created_at=record.created_at,
        created_by=record.created_by,
        updated_at=record.updated_at,
        approved_at=record.approved_at,
        approved_by=record.approved_by,
        cancelled_at=record.cancelled_at,
        cancelled_by=record.cancelled_by,
        workspace_id=(record.workspace_id.value if record.workspace_id is not None else None),
        failure_reason=record.failure_reason,
        unblocked=record.unblocked,
        visual=record.visual,
        research=record.research,
        auto_publish=record.auto_publish,
        record_version=RECORD_VERSION,
    )


def _to_entity(model: ExecutionModel) -> ExecutionRecord | None:
    """Reconstruye la entidad. None si el registro viola alguna invariante.

    Un registro escrito por otra versión o manipulado a mano no se devuelve a
    medias: `ExecutionRecord` lo rechaza en su constructor y aquí se descarta,
    exactamente como hace el adaptador JSON con un fichero inválido.
    """
    try:
        workspace_id = model.workspace_id
        return ExecutionRecord(
            execution_id=ExecutionId(model.execution_id),
            work_request_id=model.work_request_id,
            project_key=ProjectKey(model.project_key),
            agent=AgentRole(model.agent),
            risk=RiskLevel(model.risk),
            requires_human_approval=model.requires_human_approval,
            steps=_steps_from(model.steps),
            step_count=model.step_count,
            plan_fingerprint=model.plan_fingerprint,
            description_digest=model.description_digest,
            branch=AiBranch(model.branch),
            status=ExecutionStatus(model.status),
            created_at=aware(model.created_at),
            created_by=model.created_by,
            updated_at=aware(model.updated_at),
            approved_at=aware_or_none(model.approved_at),
            approved_by=model.approved_by,
            cancelled_at=aware_or_none(model.cancelled_at),
            cancelled_by=model.cancelled_by,
            workspace_id=(WorkspaceId(workspace_id) if workspace_id is not None else None),
            failure_reason=model.failure_reason,
            unblocked=bool(model.unblocked),
            visual=bool(model.visual),
            research=bool(model.research),
            auto_publish=bool(model.auto_publish),
        )
    except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "registro_de_ejecucion_invalido",
            execution_id=model.execution_id,
            error=type(exc).__name__,
        )
        return None


def _steps_from(value: object) -> tuple[ExecutionStep, ...]:
    if not isinstance(value, list):
        raise TypeError("Las fases deben ser una lista.")
    return tuple(
        ExecutionStep(order=int(step["order"]), kind=PlanStepKind(str(step["kind"])))
        for step in value
    )
