"""Registro de workspaces en PostgreSQL (ADR 0012).

Adaptador alternativo a `JsonWorkspaceRegistry`, con el **mismo contrato**:
`save` sobrescribe de forma atómica (upsert por clave primaria), `delete` no
falla si no existe, y `get`/`list_all` descartan un registro que no se pueda
reconstruir como entidad válida. Las entidades del dominio NO cambian.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId, WorkspaceRecord
from app.domain.exceptions import DomainValidationError
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.infrastructure.db.models import RECORD_VERSION, WorkspaceModel
from app.infrastructure.db.timestamps import aware

logger = get_logger(__name__)


class PostgresWorkspaceRegistry(WorkspaceRegistry):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def save(self, record: WorkspaceRecord) -> None:
        with self._session_factory() as session:
            session.merge(_to_model(record))
            session.commit()

    def get(self, workspace_id: WorkspaceId) -> WorkspaceRecord | None:
        with self._session_factory() as session:
            model = session.get(WorkspaceModel, workspace_id.value)
            return _to_entity(model) if model is not None else None

    def list_all(self) -> tuple[WorkspaceRecord, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(WorkspaceModel).order_by(WorkspaceModel.workspace_id)
            ).all()
            registros = [_to_entity(model) for model in models]
            return tuple(registro for registro in registros if registro is not None)

    def delete(self, workspace_id: WorkspaceId) -> None:
        with self._session_factory() as session:
            model = session.get(WorkspaceModel, workspace_id.value)
            if model is not None:
                session.delete(model)
                session.commit()


# --- Traducción dominio <-> ORM --------------------------------------------


def _to_model(record: WorkspaceRecord) -> WorkspaceModel:
    return WorkspaceModel(
        workspace_id=record.workspace_id.value,
        project_key=record.project_key.value,
        branch=record.branch.value,
        base_branch=record.base_branch,
        path=str(record.path),
        created_at=record.created_at,
        created_by=record.created_by,
        record_version=RECORD_VERSION,
    )


def _to_entity(model: WorkspaceModel) -> WorkspaceRecord | None:
    try:
        return WorkspaceRecord(
            workspace_id=WorkspaceId(model.workspace_id),
            project_key=ProjectKey(model.project_key),
            branch=AiBranch(model.branch),
            base_branch=model.base_branch,
            path=Path(model.path),
            created_at=aware(model.created_at),
            created_by=model.created_by,
        )
    except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "registro_de_workspace_invalido",
            workspace_id=model.workspace_id,
            error=type(exc).__name__,
        )
        return None
