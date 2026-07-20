"""Registro de entregas en ficheros JSON. Sin base de datos.

Un fichero por ejecución en `/opt/cmg-ai-factory/state/deliveries/`, nombrado con
el `execution_id` (ya rechaza barras y puntos, así que no puede escapar del
directorio). A diferencia de los demás registros del proyecto, aquí solo hay
`save`: una entrega nueva sustituye a la anterior de la misma ejecución, porque
eso es justo lo que permite un reintento manual sin perder rastro de que hubo un
intento previo (ese intento ya se registró en su día; lo que importa para operar
la fábrica es el desenlace más reciente).

Mismas garantías que los demás registros JSON: escritura atómica (temporal en el
mismo directorio + `os.replace`), permisos restrictivos, marca `managed_by` para
no adoptar ficheros ajenos.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.command_run import CommandOutput, CommandRunStatus
from app.domain.entities.delivery import (
    Delivery,
    DeliveryCommandKind,
    DeliveryCommandResult,
    DeliveryPhaseName,
    DeliveryPhaseResult,
    DeliveryPhaseStatus,
    DeliveryStatus,
)
from app.domain.entities.project_command import CommandName
from app.domain.entities.project_key import ProjectKey
from app.domain.ports.delivery_registry import DeliveryRegistry
from app.domain.ports.git_provider import PullRequest

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonDeliveryRegistry(DeliveryRegistry):
    def __init__(self, root: Path) -> None:
        # Construir el registro no toca el disco: el directorio se crea al
        # primer guardado, igual que el resto de registros de la fábrica.
        self._root = root

    def save(self, delivery: Delivery) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        # Temporal en el MISMO directorio: os.replace solo es atómico dentro
        # del mismo sistema de ficheros.
        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(delivery))
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._path_for(delivery.execution_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, execution_id: str) -> Delivery | None:
        return self._load(self._path_for(execution_id))

    # --- Interno ------------------------------------------------------------

    def _path_for(self, execution_id: str) -> Path:
        return self._root / f"{execution_id}.json"

    def _serialize(self, delivery: Delivery) -> str:
        return json.dumps(self._to_dict(delivery), indent=2, ensure_ascii=False)

    @staticmethod
    def _to_dict(delivery: Delivery) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "execution_id": delivery.execution_id,
            "project_key": delivery.project_key.value,
            "branch": delivery.branch,
            "base_branch": delivery.base_branch,
            "status": delivery.status.value,
            "commit_message": delivery.commit_message,
            "started_at": delivery.started_at.isoformat(),
            "finished_at": delivery.finished_at.isoformat(),
            "warnings": list(delivery.warnings),
            "phases": [
                {"name": phase.name.value, "status": phase.status.value, "detail": phase.detail}
                for phase in delivery.phases
            ],
            "command_results": [
                {
                    "kind": result.kind.value,
                    "command_name": result.command_name.value,
                    "status": result.status.value,
                    "exit_code": result.exit_code,
                    "output": {
                        "stdout": result.output.stdout,
                        "stderr": result.output.stderr,
                        "stdout_truncated": result.output.stdout_truncated,
                        "stderr_truncated": result.output.stderr_truncated,
                    },
                }
                for result in delivery.command_results
            ],
            "pull_request": (
                None
                if delivery.pull_request is None
                else {
                    "number": delivery.pull_request.number,
                    "url": delivery.pull_request.url,
                    "title": delivery.pull_request.title,
                    "branch": delivery.pull_request.branch,
                }
            ),
        }

    def _load(self, path: Path) -> Delivery | None:
        """Lee una entrega. None si falta, es ilegible o no es nuestra."""
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("registro_de_entrega_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("registro_de_entrega_ajeno", file=path.name)
            return None

        try:
            pr = datos.get("pull_request")
            return Delivery(
                execution_id=str(datos["execution_id"]),
                project_key=ProjectKey(str(datos["project_key"])),
                branch=str(datos["branch"]),
                base_branch=str(datos["base_branch"]),
                status=DeliveryStatus(str(datos["status"])),
                phases=tuple(
                    DeliveryPhaseResult(
                        name=DeliveryPhaseName(str(fase["name"])),
                        status=DeliveryPhaseStatus(str(fase["status"])),
                        detail=(None if fase.get("detail") is None else str(fase["detail"])),
                    )
                    for fase in datos["phases"]
                ),
                commit_message=str(datos["commit_message"]),
                started_at=datetime.fromisoformat(str(datos["started_at"])),
                finished_at=datetime.fromisoformat(str(datos["finished_at"])),
                pull_request=(
                    None
                    if pr is None
                    else PullRequest(
                        number=int(pr["number"]),
                        url=str(pr["url"]),
                        title=str(pr["title"]),
                        branch=str(pr["branch"]),
                    )
                ),
                warnings=tuple(str(w) for w in datos.get("warnings", ())),
                command_results=tuple(
                    DeliveryCommandResult(
                        kind=DeliveryCommandKind(str(r["kind"])),
                        command_name=CommandName(str(r["command_name"])),
                        status=CommandRunStatus(str(r["status"])),
                        exit_code=(None if r.get("exit_code") is None else int(r["exit_code"])),
                        output=CommandOutput(
                            stdout=str(r["output"].get("stdout", "")),
                            stderr=str(r["output"].get("stderr", "")),
                            stdout_truncated=bool(r["output"].get("stdout_truncated", False)),
                            stderr_truncated=bool(r["output"].get("stderr_truncated", False)),
                        ),
                    )
                    for r in datos.get("command_results", ())
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("registro_de_entrega_invalido", file=path.name, error=type(exc).__name__)
            return None
