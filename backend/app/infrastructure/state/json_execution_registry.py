"""Registro de ejecuciones en ficheros JSON. Sin base de datos (ADR 0003, 0008).

Un fichero por ejecución en `/opt/cmg-ai-factory/state/executions/`. Mismas
garantías que el registro de workspaces:

- **Escritura atómica**: temporal en el mismo directorio y `os.replace`.
- **Permisos restrictivos**: 0700 el directorio, 0600 los ficheros.
- **`managed_by`**: sin la marca, el registro no es nuestro y se ignora.

Y una más, propia de este registro:

- **Creación exclusiva**: `save_new` abre con `O_CREAT | O_EXCL`, así que dos
  peticiones simultáneas con el mismo identificador no pueden crear las dos. Es
  el sistema de ficheros quien arbitra, no una comprobación previa que otra
  petición pueda adelantar.

**Qué NO se guarda**: la descripción de la petición (solo su digest), el texto de
los pasos —que la incrusta— y cualquier ruta absoluta. La ruta del workspace vive
en el registro de workspaces, no aquí.

**Qué sí se guarda de los pasos**: sus fases, como `(orden, código estable)`. El
código pertenece a un conjunto cerrado, así que no puede transportar texto libre.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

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
from app.domain.ports.execution_registry import (
    ExecutionAlreadyExistsError,
    ExecutionRegistry,
)

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonExecutionRegistry(ExecutionRegistry):
    def __init__(self, root: Path) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._root = root

    def save_new(self, record: ExecutionRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(record.execution_id)

        # O_EXCL: si el fichero ya existe, falla. Aquí está la garantía de que
        # no hay dos ejecuciones para la misma petición, incluso en carrera.
        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise ExecutionAlreadyExistsError(record.execution_id.value) from exc

        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(record))
                fichero.flush()
                os.fsync(fichero.fileno())
        except BaseException:
            # Un fichero a medio escribir sería un registro corrupto que además
            # bloquearía para siempre ese identificador.
            destino.unlink(missing_ok=True)
            raise

    def update(self, record: ExecutionRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        # Temporal en el MISMO directorio: os.replace solo es atómico dentro del
        # mismo sistema de ficheros.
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

    def get(self, execution_id: ExecutionId) -> ExecutionRecord | None:
        return self._load(self._path_for(execution_id))

    def list_all(self) -> tuple[ExecutionRecord, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(registro for registro in registros if registro is not None)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, execution_id: ExecutionId) -> Path:
        # ExecutionId ya rechaza barras y puntos, así que no puede escapar del
        # directorio; el sufijo se añade aquí y no viene de fuera.
        return self._root / f"{execution_id.value}.json"

    def _serialize(self, record: ExecutionRecord) -> str:
        return json.dumps(self._to_dict(record), indent=2, ensure_ascii=False)

    @staticmethod
    def _to_dict(record: ExecutionRecord) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "execution_id": record.execution_id.value,
            "work_request_id": record.work_request_id,
            "project_key": record.project_key.value,
            "agent": record.agent.value,
            "risk": record.risk.value,
            "requires_human_approval": record.requires_human_approval,
            "steps": [{"order": step.order, "kind": step.kind.value} for step in record.steps],
            "step_count": record.step_count,
            "plan_fingerprint": record.plan_fingerprint,
            "description_digest": record.description_digest,
            "branch": record.branch.value,
            "status": record.status.value,
            "created_at": record.created_at.isoformat(),
            "created_by": record.created_by,
            "updated_at": record.updated_at.isoformat(),
            "approved_at": _iso_or_none(record.approved_at),
            "approved_by": record.approved_by,
            "cancelled_at": _iso_or_none(record.cancelled_at),
            "cancelled_by": record.cancelled_by,
            "workspace_id": (
                record.workspace_id.value if record.workspace_id is not None else None
            ),
            "failure_reason": record.failure_reason,
            "unblocked": record.unblocked,
            "visual": record.visual,
            "research": record.research,
        }

    def _load(self, path: Path) -> ExecutionRecord | None:
        """Lee un registro. None si falta, es ilegible o no es nuestro."""
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_ejecucion_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_ejecucion_ajeno", file=path.name)
            return None

        try:
            workspace_id = datos.get("workspace_id")
            return ExecutionRecord(
                execution_id=ExecutionId(str(datos["execution_id"])),
                work_request_id=str(datos["work_request_id"]),
                project_key=ProjectKey(str(datos["project_key"])),
                agent=AgentRole(str(datos["agent"])),
                risk=RiskLevel(str(datos["risk"])),
                requires_human_approval=bool(datos["requires_human_approval"]),
                steps=_steps_from(datos["steps"]),
                step_count=int(datos["step_count"]),
                plan_fingerprint=str(datos["plan_fingerprint"]),
                description_digest=str(datos["description_digest"]),
                branch=AiBranch(str(datos["branch"])),
                status=ExecutionStatus(str(datos["status"])),
                created_at=datetime.fromisoformat(str(datos["created_at"])),
                created_by=str(datos["created_by"]),
                updated_at=datetime.fromisoformat(str(datos["updated_at"])),
                approved_at=_datetime_or_none(datos.get("approved_at")),
                approved_by=_str_or_none(datos.get("approved_by")),
                cancelled_at=_datetime_or_none(datos.get("cancelled_at")),
                cancelled_by=_str_or_none(datos.get("cancelled_by")),
                workspace_id=(WorkspaceId(str(workspace_id)) if workspace_id is not None else None),
                failure_reason=_str_or_none(datos.get("failure_reason")),
                unblocked=bool(datos.get("unblocked", False)),
                visual=bool(datos.get("visual", False)),
                research=bool(datos.get("research", False)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "registro_de_ejecucion_invalido", file=path.name, error=type(exc).__name__
            )
            return None


def _steps_from(value: object) -> tuple[ExecutionStep, ...]:
    """Reconstruye las fases. Un código desconocido invalida el registro entero.

    `PlanStepKind(...)` lanza ValueError si el valor no está en el conjunto, y
    quien llama lo traduce en "registro inválido": preferimos descartar un
    registro que no entendemos a devolverlo a medias.
    """
    if not isinstance(value, list):
        raise TypeError("Las fases deben ser una lista.")
    return tuple(
        ExecutionStep(order=int(step["order"]), kind=PlanStepKind(str(step["kind"])))
        for step in value
    )


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _datetime_or_none(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


def _str_or_none(value: object) -> str | None:
    return str(value) if value is not None else None
