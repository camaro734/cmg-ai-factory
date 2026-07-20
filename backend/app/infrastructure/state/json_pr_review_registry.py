"""Registro de revisiones automáticas de Pull Requests en ficheros JSON.

Un fichero por ejecución en `/opt/cmg-ai-factory/state/pr_reviews/`, con las
mismas garantías que los demás registros (ver `json_agent_run_registry.py`):

- **Escritura atómica**: temporal en el mismo directorio y `os.replace`.
- **Permisos restrictivos**: 0700 el directorio, 0600 los ficheros.
- **`managed_by`**: sin la marca, el registro no es nuestro y se ignora.
- **Creación exclusiva**: `save_new` abre con `O_CREAT | O_EXCL`.

**Qué NO se guarda**: el diff, la lista de archivos cambiados, el título ni la
descripción del Pull Request que se le pidió al modelo — solo su veredicto
estructurado (ver `domain/entities/pr_review.py`).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.execution import ExecutionId
from app.domain.entities.pr_review import PullRequestReview, PullRequestReviewVerdict
from app.domain.ports.pr_review_registry import (
    PullRequestReviewAlreadyExistsError,
    PullRequestReviewRegistry,
)

logger = get_logger(__name__)

MANAGED_BY = "cmg-ai-factory"
RECORD_VERSION = 1

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonPullRequestReviewRegistry(PullRequestReviewRegistry):
    def __init__(self, root: Path) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._root = root

    def save_new(self, review: PullRequestReview) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(review.execution_id)

        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise PullRequestReviewAlreadyExistsError(review.execution_id) from exc

        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(review))
                fichero.flush()
                os.fsync(fichero.fileno())
        except BaseException:
            destino.unlink(missing_ok=True)
            raise

    def update(self, review: PullRequestReview) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(self._serialize(review))
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._path_for(review.execution_id))
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

    def get(self, execution_id: ExecutionId) -> PullRequestReview | None:
        return self._load(self._path_for(execution_id.value))

    def list_all(self) -> tuple[PullRequestReview, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(registro for registro in registros if registro is not None)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, execution_id: str) -> Path:
        # ExecutionId ya rechaza barras y puntos, así que no puede escapar del
        # directorio; el sufijo se añade aquí y no viene de fuera.
        return self._root / f"{execution_id}.json"

    def _serialize(self, review: PullRequestReview) -> str:
        return json.dumps(self._to_dict(review), indent=2, ensure_ascii=False)

    @staticmethod
    def _to_dict(review: PullRequestReview) -> dict[str, object]:
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "execution_id": review.execution_id,
            "pull_request_number": review.pull_request_number,
            "pull_request_url": review.pull_request_url,
            "model": review.model,
            "verdict": review.verdict.value,
            "summary": review.summary,
            "risks": list(review.risks),
            "recommended_tests": list(review.recommended_tests),
            "created_at": review.created_at.isoformat(),
        }

    def _load(self, path: Path) -> PullRequestReview | None:
        """Lee un registro. None si falta, es ilegible o no es nuestro."""
        try:
            datos = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            logger.warning("revision_pr_ilegible", file=path.name)
            return None

        if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
            logger.warning("revision_pr_ajena", file=path.name)
            return None

        try:
            return PullRequestReview(
                execution_id=str(datos["execution_id"]),
                pull_request_number=int(datos["pull_request_number"]),
                pull_request_url=str(datos["pull_request_url"]),
                model=str(datos["model"]),
                verdict=PullRequestReviewVerdict(str(datos["verdict"])),
                summary=str(datos["summary"]),
                created_at=datetime.fromisoformat(str(datos["created_at"])),
                risks=tuple(str(riesgo) for riesgo in datos.get("risks", ())),
                recommended_tests=tuple(
                    str(prueba) for prueba in datos.get("recommended_tests", ())
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("revision_pr_invalida", file=path.name, error=type(exc).__name__)
            return None
