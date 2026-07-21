"""Registro de ejecuciones de agente en PostgreSQL (ADR 0012).

Adaptador alternativo a `JsonAgentRunRegistry`, con el **mismo contrato**:
`save_new` es exclusivo (lo arbitra la clave primaria), `update` reemplaza de
forma atómica, y `get`/`list_all` descartan un registro que no se pueda
reconstruir como entidad válida. Las entidades del dominio NO cambian.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.agent_run import (
    AgentRunId,
    AgentRunRecord,
    AgentRunStatus,
    WorkspaceChanges,
)
from app.domain.entities.command_run import CommandOutput
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError
from app.domain.ports.agent_run_registry import (
    AgentRunAlreadyExistsError,
    AgentRunRegistry,
)
from app.infrastructure.db.models import RECORD_VERSION, AgentRunModel
from app.infrastructure.db.timestamps import aware, aware_or_none

logger = get_logger(__name__)


class PostgresAgentRunRegistry(AgentRunRegistry):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def save_new(self, record: AgentRunRecord) -> None:
        with self._session_factory() as session:
            session.add(_to_model(record))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise AgentRunAlreadyExistsError(record.agent_run_id.value) from exc

    def update(self, record: AgentRunRecord) -> None:
        with self._session_factory() as session:
            session.merge(_to_model(record))
            session.commit()

    def get(self, agent_run_id: AgentRunId) -> AgentRunRecord | None:
        with self._session_factory() as session:
            model = session.get(AgentRunModel, agent_run_id.value)
            return _to_entity(model) if model is not None else None

    def list_all(self) -> tuple[AgentRunRecord, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(AgentRunModel).order_by(AgentRunModel.agent_run_id)
            ).all()
            registros = [_to_entity(model) for model in models]
            return tuple(registro for registro in registros if registro is not None)


# --- Traducción dominio <-> ORM --------------------------------------------


def _to_model(record: AgentRunRecord) -> AgentRunModel:
    return AgentRunModel(
        agent_run_id=record.agent_run_id.value,
        agent_run_request_id=record.agent_run_request_id,
        execution_id=record.execution_id,
        workspace_id=record.workspace_id.value,
        project_key=record.project_key.value,
        model=record.model,
        status=record.status.value,
        timeout_seconds=record.timeout_seconds,
        started_at=record.started_at,
        requested_by=record.requested_by,
        prompt_digest=record.prompt_digest,
        plan_fingerprint=record.plan_fingerprint,
        prompt_chars=record.prompt_chars,
        finished_at=record.finished_at,
        exit_code=record.exit_code,
        duration_ms=record.duration_ms,
        output={
            "stdout": record.output.stdout,
            "stderr": record.output.stderr,
            "stdout_truncated": record.output.stdout_truncated,
            "stderr_truncated": record.output.stderr_truncated,
        },
        changes=_changes_to_dict(record.changes),
        warnings=list(record.warnings),
        record_version=RECORD_VERSION,
    )


def _to_entity(model: AgentRunModel) -> AgentRunRecord | None:
    try:
        salida = model.output or {}
        return AgentRunRecord(
            agent_run_id=AgentRunId(model.agent_run_id),
            agent_run_request_id=model.agent_run_request_id,
            execution_id=model.execution_id,
            workspace_id=WorkspaceId(model.workspace_id),
            project_key=ProjectKey(model.project_key),
            model=model.model,
            status=AgentRunStatus(model.status),
            timeout_seconds=model.timeout_seconds,
            started_at=aware(model.started_at),
            requested_by=model.requested_by,
            prompt_digest=model.prompt_digest,
            plan_fingerprint=model.plan_fingerprint,
            prompt_chars=model.prompt_chars,
            finished_at=aware_or_none(model.finished_at),
            exit_code=model.exit_code,
            duration_ms=model.duration_ms,
            output=CommandOutput(
                stdout=str(salida.get("stdout", "")),
                stderr=str(salida.get("stderr", "")),
                stdout_truncated=bool(salida.get("stdout_truncated", False)),
                stderr_truncated=bool(salida.get("stderr_truncated", False)),
            ),
            changes=_changes_from(model.changes),
            warnings=tuple(str(aviso) for aviso in (model.warnings or ())),
        )
    except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "registro_de_agente_invalido",
            agent_run_id=model.agent_run_id,
            error=type(exc).__name__,
        )
        return None


def _changes_to_dict(changes: WorkspaceChanges | None) -> dict[str, object] | None:
    if changes is None:
        return None
    return {
        "files_modified": changes.files_modified,
        "files_created": changes.files_created,
        "files_deleted": changes.files_deleted,
        "lines_added": changes.lines_added,
        "lines_removed": changes.lines_removed,
        "paths": list(changes.paths),
        "paths_truncated": changes.paths_truncated,
    }


def _changes_from(value: object) -> WorkspaceChanges | None:
    """Reconstruye el resumen de cambios, reaplicando sus invariantes.

    Un resumen con una ruta absoluta dentro lo rechaza `WorkspaceChanges` en su
    constructor y el registro entero se descarta, igual que en el adaptador JSON.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise TypeError("El resumen de cambios no tiene la forma esperada.")

    return WorkspaceChanges(
        files_modified=int(value.get("files_modified", 0)),
        files_created=int(value.get("files_created", 0)),
        files_deleted=int(value.get("files_deleted", 0)),
        lines_added=int(value.get("lines_added", 0)),
        lines_removed=int(value.get("lines_removed", 0)),
        paths=tuple(str(ruta) for ruta in value.get("paths", ())),
        paths_truncated=bool(value.get("paths_truncated", False)),
    )
