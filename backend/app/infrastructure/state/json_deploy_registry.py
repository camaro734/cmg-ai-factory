"""Registro de despliegues en ficheros JSON (ADR 0017, ADR 0012).

Un fichero por despliegue en `state/deploys/`, nombrado con el `deploy_id`.
`save_new` es exclusivo (`O_CREAT | O_EXCL`); `update` es atómico. Mismas
garantías que los demás registros JSON: permisos restrictivos, marca `managed_by`,
y un registro ilegible se omite en lugar de romper.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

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

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonDeployRegistry(DeployRegistry):
    def __init__(self, root: Path) -> None:
        self._root = root

    def save_new(self, record: DeployRun) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(record.deploy_id)
        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise DeployAlreadyExistsError(record.deploy_id) from exc
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(record))
                fichero.flush()
                os.fsync(fichero.fileno())
        except BaseException:
            destino.unlink(missing_ok=True)
            raise

    def update(self, record: DeployRun) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(record))
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._path_for(record.deploy_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, deploy_id: str) -> DeployRun | None:
        return self._load(self._path_for(deploy_id))

    def list_all(self) -> tuple[DeployRun, ...]:
        if not self._root.exists():
            return ()
        registros = [self._load(f) for f in sorted(self._root.glob("*.json")) if f.is_file()]
        vivos = [r for r in registros if r is not None]
        return tuple(sorted(vivos, key=lambda r: r.started_at))

    # --- Interno ------------------------------------------------------------

    def _path_for(self, deploy_id: str) -> Path:
        return self._root / f"{deploy_id}.json"

    def _serialize(self, record: DeployRun) -> str:
        return json.dumps(_to_dict(record), indent=2, ensure_ascii=False)

    def _load(self, path: Path) -> DeployRun | None:
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_despliegue_ilegible", file=path.name)
            return None
        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_despliegue_ajeno", file=path.name)
            return None
        try:
            return _from_dict(datos)
        except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "registro_de_despliegue_invalido", file=path.name, error=type(exc).__name__
            )
            return None


def _to_dict(record: DeployRun) -> dict[str, object]:
    return {
        "managed_by": MANAGED_BY,
        "deploy_id": record.deploy_id,
        "status": record.status.value,
        "trigger": record.trigger.value,
        "triggered_by": record.triggered_by,
        "execution_id": record.execution_id,
        "from_commit": record.from_commit,
        "to_commit": record.to_commit,
        "started_at": record.started_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
        "finished_at": None if record.finished_at is None else record.finished_at.isoformat(),
        "failure_reason": record.failure_reason,
        "rolled_back": record.rolled_back,
        "log": list(record.log),
        "phases": _phases_to_list(record.phases),
    }


def _from_dict(datos: dict[str, Any]) -> DeployRun:
    return DeployRun(
        deploy_id=str(datos["deploy_id"]),
        status=DeployStatus(str(datos["status"])),
        trigger=DeployTriggerKind(str(datos["trigger"])),
        triggered_by=str(datos["triggered_by"]),
        execution_id=_str_or_none(datos.get("execution_id")),
        from_commit=_str_or_none(datos.get("from_commit")),
        to_commit=_str_or_none(datos.get("to_commit")),
        started_at=datetime.fromisoformat(str(datos["started_at"])),
        updated_at=datetime.fromisoformat(str(datos["updated_at"])),
        finished_at=_datetime_or_none(datos.get("finished_at")),
        failure_reason=_str_or_none(datos.get("failure_reason")),
        rolled_back=bool(datos.get("rolled_back", False)),
        log=tuple(str(line) for line in datos.get("log", ())),
        phases=_phases_from(datos["phases"]),
    )


def _phases_to_list(phases: tuple[DeployPhaseResult, ...]) -> list[dict[str, object]]:
    return [
        {
            "name": p.name.value,
            "status": p.status.value,
            "detail": p.detail,
            "started_at": None if p.started_at is None else p.started_at.isoformat(),
            "finished_at": None if p.finished_at is None else p.finished_at.isoformat(),
        }
        for p in phases
    ]


def _phases_from(value: Any) -> tuple[DeployPhaseResult, ...]:
    return tuple(
        DeployPhaseResult(
            name=DeployPhaseName(str(p["name"])),
            status=DeployPhaseStatus(str(p["status"])),
            detail=_str_or_none(p.get("detail")),
            started_at=_datetime_or_none(p.get("started_at")),
            finished_at=_datetime_or_none(p.get("finished_at")),
        )
        for p in value
    )


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def _datetime_or_none(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value))
