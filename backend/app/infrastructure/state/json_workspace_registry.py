"""Registro de workspaces en ficheros JSON. Sin base de datos (ADR 0003, 0007).

Un fichero por workspace en `/opt/cmg-ai-factory/state/workspaces/`. Se eligió
frente a un marcador dentro de `.git/worktrees/` para no depender de la
estructura interna de Git.

Garantías:

- **Escritura atómica**: se escribe un temporal en el mismo directorio y se
  renombra con `os.replace`. Nunca queda un JSON a medias.
- **Permisos restrictivos**: 0700 el directorio, 0600 los ficheros.
- **Sin secretos**: solo proyecto, rama, ruta, fecha y quién lo pidió.
- **`managed_by`**: la marca que distingue un workspace de la fábrica. Un
  worktree sin registro con esta marca se considera **no gestionado**, y el
  Workspace Manager nunca lo elimina.

Un registro ilegible o ajeno se omite del listado en lugar de romperlo: no
saber es un dato, no un 500. Tampoco se borra nada automáticamente (ADR 0007).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId, WorkspaceRecord
from app.domain.ports.workspace_registry import WorkspaceRegistry

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonWorkspaceRegistry(WorkspaceRegistry):
    def __init__(self, root: Path) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._root = root

    def save(self, record: WorkspaceRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        contenido = json.dumps(self._to_dict(record), indent=2, ensure_ascii=False)

        # Temporal en el MISMO directorio: os.replace solo es atómico dentro
        # del mismo sistema de ficheros.
        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(contenido)
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._path_for(record.workspace_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, workspace_id: WorkspaceId) -> WorkspaceRecord | None:
        return self._load(self._path_for(workspace_id))

    def list_all(self) -> tuple[WorkspaceRecord, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(registro for registro in registros if registro is not None)

    def delete(self, workspace_id: WorkspaceId) -> None:
        self._path_for(workspace_id).unlink(missing_ok=True)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, workspace_id: WorkspaceId) -> Path:
        # WorkspaceId ya rechaza barras y puntos, así que no puede escapar del
        # directorio; el sufijo se añade aquí y no viene de fuera.
        return self._root / f"{workspace_id.value}.json"

    @staticmethod
    def _to_dict(record: WorkspaceRecord) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "workspace_id": record.workspace_id.value,
            "project_key": record.project_key.value,
            "branch": record.branch.value,
            "base_branch": record.base_branch,
            "path": str(record.path),
            "created_at": record.created_at.isoformat(),
            "created_by": record.created_by,
        }

    def _load(self, path: Path) -> WorkspaceRecord | None:
        """Lee un registro. None si falta, es ilegible o no es nuestro."""
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_workspace_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            # Sin la marca no es un workspace de la fábrica: no gestionado.
            logger.warning("registro_de_workspace_ajeno", file=path.name)
            return None

        try:
            return WorkspaceRecord(
                workspace_id=WorkspaceId(str(datos["workspace_id"])),
                project_key=ProjectKey(str(datos["project_key"])),
                branch=AiBranch(str(datos["branch"])),
                base_branch=str(datos["base_branch"]),
                path=Path(str(datos["path"])),
                created_at=datetime.fromisoformat(str(datos["created_at"])),
                created_by=str(datos["created_by"]),
            )
        except (KeyError, ValueError) as exc:
            logger.warning(
                "registro_de_workspace_invalido", file=path.name, error=type(exc).__name__
            )
            return None
