"""Registro de despliegues en PostgreSQL (ADR 0017, ADR 0012).

Adaptador alternativo a `JsonDeployRegistry`, con el mismo contrato: `save_new`
exclusivo (clave primaria), `update` atómico (una transacción), y `get`/`list_all`
que descartan un registro que no se pueda reconstruir. Fases y log en JSONB.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.deploy import (
    DeployPhaseName,
    DeployPhaseResult,
    DeployPhaseStatus,
    DeployRun,
    DeployStatus,
    DeployTriggerKind,
)
from app.domain.exceptions import DomainValidationError
from app.domain.ports.deploy_registry import DeployAlreadyExistsError, DeployRegistry
from app.infrastructure.db.models import DeployRunModel
from app.infrastructure.db.timestamps import aware, aware_or_none

logger = get_logger(__name__)


class PostgresDeployRegistry(DeployRegistry):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def save_new(self, record: DeployRun) -> None:
        with self._session_factory() as session:
            session.add(_to_model(record))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise DeployAlreadyExistsError(record.deploy_id) from exc

    def update(self, record: DeployRun) -> None:
        with self._session_factory() as session:
            session.merge(_to_model(record))
            session.commit()

    def get(self, deploy_id: str) -> DeployRun | None:
        with self._session_factory() as session:
            model = session.get(DeployRunModel, deploy_id)
            return _to_entity(model) if model is not None else None

    def list_all(self) -> tuple[DeployRun, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(DeployRunModel).order_by(DeployRunModel.started_at, DeployRunModel.deploy_id)
            ).all()
            registros = [_to_entity(m) for m in models]
            return tuple(r for r in registros if r is not None)


def _to_model(record: DeployRun) -> DeployRunModel:
    return DeployRunModel(
        deploy_id=record.deploy_id,
        status=record.status.value,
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
            {
                "name": p.name.value,
                "status": p.status.value,
                "detail": p.detail,
                "started_at": None if p.started_at is None else p.started_at.isoformat(),
                "finished_at": None if p.finished_at is None else p.finished_at.isoformat(),
            }
            for p in record.phases
        ],
    )


def _to_entity(model: DeployRunModel) -> DeployRun | None:
    try:
        return DeployRun(
            deploy_id=model.deploy_id,
            status=DeployStatus(model.status),
            trigger=DeployTriggerKind(model.trigger),
            triggered_by=model.triggered_by,
            execution_id=model.execution_id,
            from_commit=model.from_commit,
            to_commit=model.to_commit,
            started_at=aware(model.started_at),
            updated_at=aware(model.updated_at),
            finished_at=aware_or_none(model.finished_at),
            failure_reason=model.failure_reason,
            rolled_back=bool(model.rolled_back),
            log=tuple(str(line) for line in (model.log or ())),
            phases=_phases_from(model.phases),
        )
    except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "registro_de_despliegue_invalido", deploy_id=model.deploy_id, error=type(exc).__name__
        )
        return None


def _phases_from(value: Any) -> tuple[DeployPhaseResult, ...]:
    return tuple(
        DeployPhaseResult(
            name=DeployPhaseName(str(p["name"])),
            status=DeployPhaseStatus(str(p["status"])),
            detail=(None if p.get("detail") is None else str(p["detail"])),
            started_at=aware_or_none(_parse(p.get("started_at"))),
            finished_at=aware_or_none(_parse(p.get("finished_at"))),
        )
        for p in value
    )


def _parse(value: object) -> Any:
    if value is None:
        return None
    from datetime import datetime

    return datetime.fromisoformat(str(value))
