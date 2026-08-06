"""Registro de pipelines en PostgreSQL (ADR 0014, ADR 0012).

Adaptador alternativo a `JsonPipelineRegistry`, con el **mismo contrato**:
`save_new` es exclusivo (lo arbitra la clave primaria: una `IntegrityError` de
clave duplicada), `update` reemplaza de forma atómica (una transacción), y
`get`/`list_all` descartan un registro que no se pueda reconstruir como entidad
válida. Las entidades del dominio NO cambian: aquí se traducen a filas y de
vuelta, con las estructuras anidadas en columnas JSONB.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.agent_run import WorkspaceChanges
from app.domain.entities.pipeline import (
    DesignPhase,
    DesignRound,
    DesignStatus,
    PipelinePhaseName,
    PipelinePhaseResult,
    PipelinePhaseStatus,
    PipelineRun,
    PipelineStatus,
    RepairRound,
    ReportArtifact,
    ResearchPhase,
    ResearchRound,
    ResearchStatus,
    SecurityFindingRecord,
    SecurityOutcome,
    VerificationRecord,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.ports.git_provider import PullRequest
from app.domain.ports.pipeline_registry import PipelineAlreadyExistsError, PipelineRegistry
from app.domain.ports.role_agent import DiscardedReference, ResearchFinding, ResearchReport
from app.infrastructure.db.models import RECORD_VERSION, PipelineRunModel
from app.infrastructure.db.timestamps import aware, aware_or_none

logger = get_logger(__name__)


class PostgresPipelineRegistry(PipelineRegistry):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def save_new(self, record: PipelineRun) -> None:
        with self._session_factory() as session:
            session.add(_to_model(record))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise PipelineAlreadyExistsError(record.execution_id) from exc

    def update(self, record: PipelineRun) -> None:
        with self._session_factory() as session:
            session.merge(_to_model(record))
            session.commit()

    def get(self, execution_id: str) -> PipelineRun | None:
        with self._session_factory() as session:
            model = session.get(PipelineRunModel, execution_id)
            return _to_entity(model) if model is not None else None

    def list_all(self) -> tuple[PipelineRun, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(PipelineRunModel).order_by(PipelineRunModel.execution_id)
            ).all()
            registros = [_to_entity(model) for model in models]
            return tuple(registro for registro in registros if registro is not None)


# --- Traducción dominio <-> ORM --------------------------------------------


def _to_model(record: PipelineRun) -> PipelineRunModel:
    return PipelineRunModel(
        execution_id=record.execution_id,
        project_key=record.project_key.value,
        branch=record.branch,
        status=record.status.value,
        requested_by=record.requested_by,
        started_at=record.started_at,
        updated_at=record.updated_at,
        finished_at=record.finished_at,
        failure_reason=record.failure_reason,
        developer_agent_run_id=record.developer_agent_run_id,
        phases=[
            {
                "name": phase.name.value,
                "status": phase.status.value,
                "detail": phase.detail,
                "started_at": None if phase.started_at is None else phase.started_at.isoformat(),
                "finished_at": None if phase.finished_at is None else phase.finished_at.isoformat(),
            }
            for phase in record.phases
        ],
        security=(
            None
            if record.security is None
            else {
                "decision": record.security.decision,
                "findings": [
                    {"kind": f.kind, "detail": f.detail} for f in record.security.findings
                ],
            }
        ),
        verifications=[
            {"name": v.name, "status": v.status, "exit_code": v.exit_code}
            for v in record.verifications
        ],
        changes=_changes_to_dict(record.changes),
        report=(
            None
            if record.report is None
            else {"path": record.report.path, "markdown": record.report.markdown}
        ),
        pull_request=(
            None
            if record.pull_request is None
            else {
                "number": record.pull_request.number,
                "url": record.pull_request.url,
                "title": record.pull_request.title,
                "branch": record.pull_request.branch,
            }
        ),
        warnings=list(record.warnings),
        repairs=[_repair_to_dict(r) for r in record.repairs],
        resolved_attempt=record.resolved_attempt,
        budget_usd=record.budget_usd,
        design=_design_to_dict(record.design),
        research=_research_to_dict(record.research),
        record_version=RECORD_VERSION,
    )


def _design_to_dict(design: DesignPhase | None) -> dict[str, Any] | None:
    if design is None:
        return None
    return {
        "status": design.status.value,
        "approved_round": design.approved_round,
        "started_at": None if design.started_at is None else design.started_at.isoformat(),
        "finished_at": None if design.finished_at is None else design.finished_at.isoformat(),
        "rounds": [
            {
                "round": r.round,
                "mockup_html": r.mockup_html,
                "notes": r.notes,
                "feedback": r.feedback,
                "created_at": None if r.created_at is None else r.created_at.isoformat(),
            }
            for r in design.rounds
        ],
    }


def _design_from(value: object) -> DesignPhase | None:
    if not isinstance(value, dict):
        return None
    aprobada = value.get("approved_round")
    return DesignPhase(
        status=DesignStatus(str(value["status"])),
        rounds=tuple(
            DesignRound(
                round=int(r["round"]),
                mockup_html=str(r["mockup_html"]),
                notes=str(r["notes"]),
                feedback=(None if r.get("feedback") is None else str(r["feedback"])),
                created_at=aware_or_none(_parse(r.get("created_at"))),
            )
            for r in value.get("rounds", ())
        ),
        approved_round=(None if aprobada is None else int(aprobada)),
        started_at=aware_or_none(_parse(value.get("started_at"))),
        finished_at=aware_or_none(_parse(value.get("finished_at"))),
    )


def _research_to_dict(research: ResearchPhase | None) -> dict[str, Any] | None:
    if research is None:
        return None
    return {
        "status": research.status.value,
        "approved_round": research.approved_round,
        "started_at": None if research.started_at is None else research.started_at.isoformat(),
        "finished_at": None if research.finished_at is None else research.finished_at.isoformat(),
        "rounds": [
            {
                "round": r.round,
                "report": _report_to_dict(r.report),
                "feedback": r.feedback,
                "created_at": None if r.created_at is None else r.created_at.isoformat(),
            }
            for r in research.rounds
        ],
    }


def _report_to_dict(report: ResearchReport) -> dict[str, Any]:
    return {
        "findings": [
            {"claim": f.claim, "relevance": f.relevance, "source_url": f.source_url}
            for f in report.findings
        ],
        "recommendations": list(report.recommendations),
        "risks": list(report.risks),
        "discarded": [{"reference": d.reference, "reason": d.reason} for d in report.discarded],
        "used_web_search": report.used_web_search,
        "queries_used": report.queries_used,
        "limitations": report.limitations,
    }


def _research_from(value: object) -> ResearchPhase | None:
    if not isinstance(value, dict):
        return None
    aprobada = value.get("approved_round")
    return ResearchPhase(
        status=ResearchStatus(str(value["status"])),
        rounds=tuple(
            ResearchRound(
                round=int(r["round"]),
                report=_report_from(r["report"]),
                feedback=(None if r.get("feedback") is None else str(r["feedback"])),
                created_at=aware_or_none(_parse(r.get("created_at"))),
            )
            for r in value.get("rounds", ())
        ),
        approved_round=(None if aprobada is None else int(aprobada)),
        started_at=aware_or_none(_parse(value.get("started_at"))),
        finished_at=aware_or_none(_parse(value.get("finished_at"))),
    )


def _report_from(value: Any) -> ResearchReport:
    return ResearchReport(
        findings=tuple(
            ResearchFinding(
                claim=str(f["claim"]),
                relevance=str(f["relevance"]),
                source_url=(None if f.get("source_url") is None else str(f["source_url"])),
            )
            for f in value.get("findings", ())
        ),
        recommendations=tuple(str(r) for r in value.get("recommendations", ())),
        risks=tuple(str(r) for r in value.get("risks", ())),
        discarded=tuple(
            DiscardedReference(reference=str(d["reference"]), reason=str(d["reason"]))
            for d in value.get("discarded", ())
        ),
        used_web_search=bool(value.get("used_web_search", False)),
        queries_used=int(value.get("queries_used", 0)),
        limitations=(None if value.get("limitations") is None else str(value["limitations"])),
    )


def _repair_to_dict(ronda: RepairRound) -> dict[str, Any]:
    return {
        "attempt": ronda.attempt,
        "phases": [
            {
                "name": phase.name.value,
                "status": phase.status.value,
                "detail": phase.detail,
                "started_at": None if phase.started_at is None else phase.started_at.isoformat(),
                "finished_at": None if phase.finished_at is None else phase.finished_at.isoformat(),
            }
            for phase in ronda.phases
        ],
        "developer_agent_run_id": ronda.developer_agent_run_id,
        "security": (
            None
            if ronda.security is None
            else {
                "decision": ronda.security.decision,
                "findings": [{"kind": f.kind, "detail": f.detail} for f in ronda.security.findings],
            }
        ),
        "verifications": [
            {"name": v.name, "status": v.status, "exit_code": v.exit_code}
            for v in ronda.verifications
        ],
        "changes": _changes_to_dict(ronda.changes),
    }


def _repairs_from(value: object) -> tuple[RepairRound, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        RepairRound(
            attempt=int(ronda["attempt"]),
            phases=_phases_from(ronda["phases"]),
            developer_agent_run_id=(
                None
                if ronda.get("developer_agent_run_id") is None
                else str(ronda["developer_agent_run_id"])
            ),
            security=_security_from(ronda.get("security")),
            verifications=tuple(
                VerificationRecord(
                    name=str(v["name"]),
                    status=str(v["status"]),
                    exit_code=(None if v.get("exit_code") is None else int(v["exit_code"])),
                )
                for v in (ronda.get("verifications") or ())
            ),
            changes=_changes_from(ronda.get("changes")),
        )
        for ronda in value
    )


def _security_from(value: object) -> SecurityOutcome | None:
    if not isinstance(value, dict):
        return None
    return SecurityOutcome(
        decision=str(value["decision"]),
        findings=tuple(
            SecurityFindingRecord(kind=str(f["kind"]), detail=str(f["detail"]))
            for f in value.get("findings", ())
        ),
    )


def _to_entity(model: PipelineRunModel) -> PipelineRun | None:
    try:
        report = model.report
        pull_request = model.pull_request
        resolved = model.resolved_attempt
        return PipelineRun(
            execution_id=model.execution_id,
            project_key=ProjectKey(model.project_key),
            branch=model.branch,
            status=PipelineStatus(model.status),
            requested_by=model.requested_by,
            started_at=aware(model.started_at),
            updated_at=aware(model.updated_at),
            finished_at=aware_or_none(model.finished_at),
            failure_reason=model.failure_reason,
            developer_agent_run_id=model.developer_agent_run_id,
            phases=_phases_from(model.phases),
            security=_security_from(model.security),
            verifications=tuple(
                VerificationRecord(
                    name=str(v["name"]),
                    status=str(v["status"]),
                    exit_code=(None if v.get("exit_code") is None else int(v["exit_code"])),
                )
                for v in (model.verifications or ())
            ),
            changes=_changes_from(model.changes),
            report=(
                None
                if not isinstance(report, dict)
                else ReportArtifact(path=str(report["path"]), markdown=str(report["markdown"]))
            ),
            pull_request=(
                None
                if not isinstance(pull_request, dict)
                else PullRequest(
                    number=int(pull_request["number"]),
                    url=str(pull_request["url"]),
                    title=str(pull_request["title"]),
                    branch=str(pull_request["branch"]),
                )
            ),
            warnings=tuple(str(w) for w in (model.warnings or ())),
            repairs=_repairs_from(model.repairs),
            resolved_attempt=(None if resolved is None else int(resolved)),
            budget_usd=float(model.budget_usd or 0.0),
            design=_design_from(model.design),
            research=_research_from(model.research),
        )
    except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "registro_de_pipeline_invalido",
            execution_id=model.execution_id,
            error=type(exc).__name__,
        )
        return None


def _phases_from(value: object) -> tuple[PipelinePhaseResult, ...]:
    if not isinstance(value, list):
        raise TypeError("Las fases deben ser una lista.")
    return tuple(
        PipelinePhaseResult(
            name=PipelinePhaseName(str(fase["name"])),
            status=PipelinePhaseStatus(str(fase["status"])),
            detail=(None if fase.get("detail") is None else str(fase["detail"])),
            started_at=aware_or_none(_parse(fase.get("started_at"))),
            finished_at=aware_or_none(_parse(fase.get("finished_at"))),
        )
        for fase in value
    )


def _changes_to_dict(changes: WorkspaceChanges | None) -> dict[str, Any] | None:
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
    if not isinstance(value, dict):
        return None
    return WorkspaceChanges(
        files_modified=int(value.get("files_modified", 0)),
        files_created=int(value.get("files_created", 0)),
        files_deleted=int(value.get("files_deleted", 0)),
        lines_added=int(value.get("lines_added", 0)),
        lines_removed=int(value.get("lines_removed", 0)),
        paths=tuple(str(ruta) for ruta in value.get("paths", ())),
        paths_truncated=bool(value.get("paths_truncated", False)),
    )


def _parse(value: object) -> Any:
    """Convierte un ISO-8601 guardado en JSONB de vuelta a datetime (o None)."""
    if value is None:
        return None
    from datetime import datetime

    return datetime.fromisoformat(str(value))
