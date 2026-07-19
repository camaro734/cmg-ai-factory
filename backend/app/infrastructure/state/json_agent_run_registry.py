"""Registro de ejecuciones de agente en ficheros JSON. Sin base de datos.

Un fichero por ejecución de agente en `/opt/cmg-ai-factory/state/agent_runs/`,
con las mismas garantías que los registros anteriores:

- **Escritura atómica**: temporal en el mismo directorio y `os.replace`.
- **Permisos restrictivos**: 0700 el directorio, 0600 los ficheros.
- **`managed_by`**: sin la marca, el registro no es nuestro y se ignora.
- **Creación exclusiva**: `save_new` abre con `O_CREAT | O_EXCL`, así que un
  `agent_run_request_id` ya usado no puede sobrescribir el resultado anterior.

**Qué NO se guarda**: la descripción de la tarea, el prompt, el `argv`, las
variables de entorno, rutas absolutas, el diff ni la salida completa. Del prompt
solo queda su digest, su longitud y la huella del plan; de los cambios, sus
recuentos y rutas relativas. Ver ADR 0010.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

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
from app.domain.ports.agent_run_registry import (
    AgentRunAlreadyExistsError,
    AgentRunRegistry,
)

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonAgentRunRegistry(AgentRunRegistry):
    def __init__(self, root: Path) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._root = root

    def save_new(self, record: AgentRunRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(record.agent_run_id)

        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise AgentRunAlreadyExistsError(record.agent_run_id.value) from exc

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

    def update(self, record: AgentRunRecord) -> None:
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
            os.replace(temporal, self._path_for(record.agent_run_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, agent_run_id: AgentRunId) -> AgentRunRecord | None:
        return self._load(self._path_for(agent_run_id))

    def list_all(self) -> tuple[AgentRunRecord, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(registro for registro in registros if registro is not None)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, agent_run_id: AgentRunId) -> Path:
        # AgentRunId ya rechaza barras y puntos, así que no puede escapar del
        # directorio; el sufijo se añade aquí y no viene de fuera.
        return self._root / f"{agent_run_id.value}.json"

    def _serialize(self, record: AgentRunRecord) -> str:
        return json.dumps(self._to_dict(record), indent=2, ensure_ascii=False)

    @staticmethod
    def _to_dict(record: AgentRunRecord) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "agent_run_id": record.agent_run_id.value,
            "agent_run_request_id": record.agent_run_request_id,
            "execution_id": record.execution_id,
            "workspace_id": record.workspace_id.value,
            "project_key": record.project_key.value,
            "model": record.model,
            "status": record.status.value,
            "timeout_seconds": record.timeout_seconds,
            "started_at": record.started_at.isoformat(),
            "requested_by": record.requested_by,
            # Del prompt solo queda esto: ni el texto, ni la descripción.
            "prompt_digest": record.prompt_digest,
            "plan_fingerprint": record.plan_fingerprint,
            "prompt_chars": record.prompt_chars,
            "finished_at": (
                record.finished_at.isoformat() if record.finished_at is not None else None
            ),
            "exit_code": record.exit_code,
            "duration_ms": record.duration_ms,
            "output": {
                "stdout": record.output.stdout,
                "stderr": record.output.stderr,
                "stdout_truncated": record.output.stdout_truncated,
                "stderr_truncated": record.output.stderr_truncated,
            },
            "changes": _changes_to_dict(record.changes),
            "warnings": list(record.warnings),
        }

    def _load(self, path: Path) -> AgentRunRecord | None:
        """Lee un registro. None si falta, es ilegible o no es nuestro."""
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_agente_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_agente_ajeno", file=path.name)
            return None

        try:
            salida = datos.get("output") or {}
            return AgentRunRecord(
                agent_run_id=AgentRunId(str(datos["agent_run_id"])),
                agent_run_request_id=str(datos["agent_run_request_id"]),
                execution_id=str(datos["execution_id"]),
                workspace_id=WorkspaceId(str(datos["workspace_id"])),
                project_key=ProjectKey(str(datos["project_key"])),
                model=str(datos["model"]),
                status=AgentRunStatus(str(datos["status"])),
                timeout_seconds=int(datos["timeout_seconds"]),
                started_at=datetime.fromisoformat(str(datos["started_at"])),
                requested_by=str(datos["requested_by"]),
                prompt_digest=str(datos["prompt_digest"]),
                plan_fingerprint=str(datos["plan_fingerprint"]),
                prompt_chars=int(datos["prompt_chars"]),
                finished_at=_datetime_or_none(datos.get("finished_at")),
                exit_code=_int_or_none(datos.get("exit_code")),
                duration_ms=_int_or_none(datos.get("duration_ms")),
                output=CommandOutput(
                    stdout=str(salida.get("stdout", "")),
                    stderr=str(salida.get("stderr", "")),
                    stdout_truncated=bool(salida.get("stdout_truncated", False)),
                    stderr_truncated=bool(salida.get("stderr_truncated", False)),
                ),
                changes=_changes_from(datos.get("changes")),
                warnings=tuple(str(aviso) for aviso in datos.get("warnings", ())),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("registro_de_agente_invalido", file=path.name, error=type(exc).__name__)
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
    """Reconstruye el resumen de cambios. Las invariantes se vuelven a aplicar.

    Un registro escrito por otra versión —o manipulado a mano— con una ruta
    absoluta dentro no se devuelve a medias: `WorkspaceChanges` lo rechaza en su
    constructor y el registro entero se descarta.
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


def _datetime_or_none(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


def _int_or_none(value: object) -> int | None:
    return None if value is None else int(str(value))
