"""Registro de ejecuciones de comando en ficheros JSON. Sin base de datos.

Un fichero por ejecución de comando en `/opt/cmg-ai-factory/state/command_runs/`,
con las mismas garantías que los registros de workspaces y ejecuciones:

- **Escritura atómica**: temporal en el mismo directorio y `os.replace`.
- **Permisos restrictivos**: 0700 el directorio, 0600 los ficheros.
- **`managed_by`**: sin la marca, el registro no es nuestro y se ignora.
- **Creación exclusiva**: `save_new` abre con `O_CREAT | O_EXCL`, así que un
  `run_request_id` ya usado no puede sobrescribir el resultado anterior.

**Qué NO se guarda**: rutas absolutas, variables de entorno, el `argv` ejecutado
—vive en el catálogo, que es la fuente de verdad— ni la salida completa. La
salida que llega aquí ya pasó por `output_safety.safe_output`, y `CommandOutput`
rechaza en su constructor todo lo que supere el límite o contenga rutas.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.command_run import (
    CommandOutput,
    CommandRunId,
    CommandRunRecord,
    CommandRunStatus,
)
from app.domain.entities.project_command import CommandName
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.ports.command_run_registry import (
    CommandRunAlreadyExistsError,
    CommandRunRegistry,
)

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonCommandRunRegistry(CommandRunRegistry):
    def __init__(self, root: Path) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._root = root

    def save_new(self, record: CommandRunRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(record.run_id)

        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise CommandRunAlreadyExistsError(record.run_id.value) from exc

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

    def update(self, record: CommandRunRecord) -> None:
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
            os.replace(temporal, self._path_for(record.run_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, run_id: CommandRunId) -> CommandRunRecord | None:
        return self._load(self._path_for(run_id))

    def list_all(self) -> tuple[CommandRunRecord, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(registro for registro in registros if registro is not None)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, run_id: CommandRunId) -> Path:
        # CommandRunId ya rechaza barras y puntos, así que no puede escapar del
        # directorio; el sufijo se añade aquí y no viene de fuera.
        return self._root / f"{run_id.value}.json"

    def _serialize(self, record: CommandRunRecord) -> str:
        return json.dumps(self._to_dict(record), indent=2, ensure_ascii=False)

    @staticmethod
    def _to_dict(record: CommandRunRecord) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "run_id": record.run_id.value,
            "run_request_id": record.run_request_id,
            "execution_id": record.execution_id,
            "workspace_id": record.workspace_id.value,
            "project_key": record.project_key.value,
            "command_name": record.command_name.value,
            "status": record.status.value,
            "timeout_seconds": record.timeout_seconds,
            "started_at": record.started_at.isoformat(),
            "requested_by": record.requested_by,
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
        }

    def _load(self, path: Path) -> CommandRunRecord | None:
        """Lee un registro. None si falta, es ilegible o no es nuestro."""
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_comando_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_comando_ajeno", file=path.name)
            return None

        try:
            salida = datos.get("output") or {}
            return CommandRunRecord(
                run_id=CommandRunId(str(datos["run_id"])),
                run_request_id=str(datos["run_request_id"]),
                execution_id=str(datos["execution_id"]),
                workspace_id=WorkspaceId(str(datos["workspace_id"])),
                project_key=ProjectKey(str(datos["project_key"])),
                command_name=CommandName(str(datos["command_name"])),
                status=CommandRunStatus(str(datos["status"])),
                timeout_seconds=int(datos["timeout_seconds"]),
                started_at=datetime.fromisoformat(str(datos["started_at"])),
                requested_by=str(datos["requested_by"]),
                finished_at=_datetime_or_none(datos.get("finished_at")),
                exit_code=_int_or_none(datos.get("exit_code")),
                duration_ms=_int_or_none(datos.get("duration_ms")),
                output=CommandOutput(
                    stdout=str(salida.get("stdout", "")),
                    stderr=str(salida.get("stderr", "")),
                    stdout_truncated=bool(salida.get("stdout_truncated", False)),
                    stderr_truncated=bool(salida.get("stderr_truncated", False)),
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("registro_de_comando_invalido", file=path.name, error=type(exc).__name__)
            return None


def _datetime_or_none(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


def _int_or_none(value: object) -> int | None:
    return None if value is None else int(str(value))
