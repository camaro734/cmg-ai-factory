"""Registro de pipelines en ficheros JSON. Sin base de datos (ADR 0014).

Un fichero por ejecución en `/opt/cmg-ai-factory/state/pipelines/`, nombrado con
el `execution_id` (que ya rechaza barras y puntos, así que no puede escapar del
directorio). `save_new` es exclusivo con `O_CREAT | O_EXCL` —un pipeline por
ejecución, arbitrado por el sistema de ficheros—; `update` es atómico (temporal
en el mismo directorio + `os.replace`) y se usa fase a fase.

Mismas garantías que los demás registros JSON: permisos restrictivos, marca
`managed_by` para no adoptar ficheros ajenos, y los registros ilegibles o
inválidos se omiten en lugar de romper el listado.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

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

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonPipelineRegistry(PipelineRegistry):
    def __init__(self, root: Path) -> None:
        # Construir el registro no toca el disco: el directorio se crea al primer
        # guardado, igual que el resto de registros de la fábrica.
        self._root = root

    def save_new(self, record: PipelineRun) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(record.execution_id)

        # O_EXCL: si ya existe, falla. Aquí está la garantía de que no hay dos
        # pipelines para la misma ejecución, incluso en carrera.
        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise PipelineAlreadyExistsError(record.execution_id) from exc

        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(record))
                fichero.flush()
                os.fsync(fichero.fileno())
        except BaseException:
            destino.unlink(missing_ok=True)
            raise

    def update(self, record: PipelineRun) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(record))
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._path_for(record.execution_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, execution_id: str) -> PipelineRun | None:
        return self._load(self._path_for(execution_id))

    def list_all(self) -> tuple[PipelineRun, ...]:
        if not self._root.exists():
            return ()
        registros = [
            self._load(fichero)
            for fichero in sorted(self._root.glob("*.json"))
            if fichero.is_file()
        ]
        return tuple(r for r in registros if r is not None)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, execution_id: str) -> Path:
        return self._root / f"{execution_id}.json"

    def _serialize(self, record: PipelineRun) -> str:
        return json.dumps(_to_dict(record), indent=2, ensure_ascii=False)

    def _load(self, path: Path) -> PipelineRun | None:
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_pipeline_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_pipeline_ajeno", file=path.name)
            return None

        try:
            return _from_dict(datos)
        except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "registro_de_pipeline_invalido", file=path.name, error=type(exc).__name__
            )
            return None


def _phases_to_list(phases: tuple[PipelinePhaseResult, ...]) -> list[dict[str, object]]:
    return [
        {
            "name": phase.name.value,
            "status": phase.status.value,
            "detail": phase.detail,
            "started_at": None if phase.started_at is None else phase.started_at.isoformat(),
            "finished_at": None if phase.finished_at is None else phase.finished_at.isoformat(),
        }
        for phase in phases
    ]


def _phases_from(value: Any) -> tuple[PipelinePhaseResult, ...]:
    return tuple(
        PipelinePhaseResult(
            name=PipelinePhaseName(str(fase["name"])),
            status=PipelinePhaseStatus(str(fase["status"])),
            detail=_str_or_none(fase.get("detail")),
            started_at=_datetime_or_none(fase.get("started_at")),
            finished_at=_datetime_or_none(fase.get("finished_at")),
        )
        for fase in value
    )


def _security_to_dict(security: SecurityOutcome | None) -> dict[str, object] | None:
    if security is None:
        return None
    return {
        "decision": security.decision,
        "findings": [{"kind": f.kind, "detail": f.detail} for f in security.findings],
    }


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


def _verifications_to_list(
    verifications: tuple[VerificationRecord, ...],
) -> list[dict[str, object]]:
    return [{"name": v.name, "status": v.status, "exit_code": v.exit_code} for v in verifications]


def _verifications_from(value: Any) -> tuple[VerificationRecord, ...]:
    return tuple(
        VerificationRecord(
            name=str(v["name"]),
            status=str(v["status"]),
            exit_code=(None if v.get("exit_code") is None else int(v["exit_code"])),
        )
        for v in (value or ())
    )


def _repair_to_dict(ronda: RepairRound) -> dict[str, object]:
    return {
        "attempt": ronda.attempt,
        "phases": _phases_to_list(ronda.phases),
        "developer_agent_run_id": ronda.developer_agent_run_id,
        "security": _security_to_dict(ronda.security),
        "verifications": _verifications_to_list(ronda.verifications),
        "changes": _changes_to_dict(ronda.changes),
    }


def _repairs_from(value: object) -> tuple[RepairRound, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        RepairRound(
            attempt=int(ronda["attempt"]),
            phases=_phases_from(ronda["phases"]),
            developer_agent_run_id=_str_or_none(ronda.get("developer_agent_run_id")),
            security=_security_from(ronda.get("security")),
            verifications=_verifications_from(ronda.get("verifications")),
            changes=_changes_from(ronda.get("changes")),
        )
        for ronda in value
    )


def _to_dict(record: PipelineRun) -> dict[str, object]:
    return {
        "managed_by": MANAGED_BY,
        "version": RECORD_VERSION,
        "execution_id": record.execution_id,
        "project_key": record.project_key.value,
        "branch": record.branch,
        "status": record.status.value,
        "requested_by": record.requested_by,
        "started_at": record.started_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
        "finished_at": None if record.finished_at is None else record.finished_at.isoformat(),
        "failure_reason": record.failure_reason,
        "warnings": list(record.warnings),
        "developer_agent_run_id": record.developer_agent_run_id,
        "phases": _phases_to_list(record.phases),
        "security": _security_to_dict(record.security),
        "verifications": _verifications_to_list(record.verifications),
        "changes": _changes_to_dict(record.changes),
        "report": (
            None
            if record.report is None
            else {"path": record.report.path, "markdown": record.report.markdown}
        ),
        "pull_request": (
            None
            if record.pull_request is None
            else {
                "number": record.pull_request.number,
                "url": record.pull_request.url,
                "title": record.pull_request.title,
                "branch": record.pull_request.branch,
            }
        ),
        "repairs": [_repair_to_dict(r) for r in record.repairs],
        "resolved_attempt": record.resolved_attempt,
        "budget_usd": record.budget_usd,
        "design": _design_to_dict(record.design),
        "research": _research_to_dict(record.research),
    }


def _from_dict(datos: dict[str, Any]) -> PipelineRun:
    report_bruto = datos.get("report")
    pr_bruto = datos.get("pull_request")
    resolved = datos.get("resolved_attempt")
    return PipelineRun(
        execution_id=str(datos["execution_id"]),
        project_key=ProjectKey(str(datos["project_key"])),
        branch=str(datos["branch"]),
        status=PipelineStatus(str(datos["status"])),
        requested_by=str(datos["requested_by"]),
        started_at=datetime.fromisoformat(str(datos["started_at"])),
        updated_at=datetime.fromisoformat(str(datos["updated_at"])),
        finished_at=_datetime_or_none(datos.get("finished_at")),
        failure_reason=_str_or_none(datos.get("failure_reason")),
        warnings=tuple(str(w) for w in datos.get("warnings", ())),
        developer_agent_run_id=_str_or_none(datos.get("developer_agent_run_id")),
        phases=_phases_from(datos["phases"]),
        security=_security_from(datos.get("security")),
        verifications=_verifications_from(datos.get("verifications")),
        changes=_changes_from(datos.get("changes")),
        report=(
            None
            if not isinstance(report_bruto, dict)
            else ReportArtifact(
                path=str(report_bruto["path"]), markdown=str(report_bruto["markdown"])
            )
        ),
        pull_request=(
            None
            if not isinstance(pr_bruto, dict)
            else PullRequest(
                number=int(pr_bruto["number"]),
                url=str(pr_bruto["url"]),
                title=str(pr_bruto["title"]),
                branch=str(pr_bruto["branch"]),
            )
        ),
        repairs=_repairs_from(datos.get("repairs")),
        resolved_attempt=(None if resolved is None else int(resolved)),
        budget_usd=float(datos.get("budget_usd", 0.0)),
        design=_design_from(datos.get("design")),
        research=_research_from(datos.get("research")),
    )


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


def _design_to_dict(design: DesignPhase | None) -> dict[str, object] | None:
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
                feedback=_str_or_none(r.get("feedback")),
                created_at=_datetime_or_none(r.get("created_at")),
            )
            for r in value.get("rounds", ())
        ),
        approved_round=(None if aprobada is None else int(aprobada)),
        started_at=_datetime_or_none(value.get("started_at")),
        finished_at=_datetime_or_none(value.get("finished_at")),
    )


def _research_to_dict(research: ResearchPhase | None) -> dict[str, object] | None:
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


def _report_to_dict(report: ResearchReport) -> dict[str, object]:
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
                feedback=_str_or_none(r.get("feedback")),
                created_at=_datetime_or_none(r.get("created_at")),
            )
            for r in value.get("rounds", ())
        ),
        approved_round=(None if aprobada is None else int(aprobada)),
        started_at=_datetime_or_none(value.get("started_at")),
        finished_at=_datetime_or_none(value.get("finished_at")),
    )


def _report_from(value: Any) -> ResearchReport:
    return ResearchReport(
        findings=tuple(
            ResearchFinding(
                claim=str(f["claim"]),
                relevance=str(f["relevance"]),
                source_url=_str_or_none(f.get("source_url")),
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
        limitations=_str_or_none(value.get("limitations")),
    )


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def _datetime_or_none(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value))
