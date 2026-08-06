"""Lo común de los registros de estado en ficheros JSON (ADR 0003).

Cada registro de la fábrica guarda una entidad por fichero con exactamente las
mismas garantías; antes de este módulo, cada adaptador las reimplementaba
copiando el mismo bloque (~40 líneas × 11 ficheros). Aquí vive una sola vez:

- **Escritura atómica** (`write_json_record`): temporal en el MISMO directorio
  —`os.replace` solo es atómico dentro del mismo sistema de ficheros—, `fsync`
  antes de renombrar, y limpieza del temporal si algo revienta. Nunca queda un
  JSON a medias.
- **Permisos restrictivos**: directorio a 0700, ficheros a 0600.
- **Lectura tolerante** (`read_json_record`): un fichero que falta es `None`;
  uno ilegible o sin la marca `managed_by` se descarta con un aviso en el log,
  nunca con un 500 — no saber es un dato. Qué campos tiene el registro y cómo
  se convierten en entidad sigue siendo asunto de cada adaptador.
- **Conversores** `iso_or_none`/`str_or_none`/`datetime_or_none`/`int_or_none`
  para los campos opcionales que todos los registros repiten.

Este módulo es, junto con los dos logs de auditoría JSONL, el único punto de
E/S de los registros JSON: la lista de adaptadores autorizados a leer disco
(`test_project_catalog.py`) lo refleja.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger

logger = get_logger(__name__)

#: La marca que distingue un registro de la fábrica de cualquier otro fichero.
MANAGED_BY = "cmg-ai-factory"

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


def write_json_record(directory: Path, target: Path, payload: Mapping[str, object]) -> None:
    """Vuelca `payload` en `target` de forma atómica, creando `directory` si falta.

    El directorio no se crea al construir el adaptador sino aquí, en el primer
    guardado: construir la aplicación no debe tener efectos en el disco.
    """
    directory.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

    contenido = json.dumps(payload, indent=2, ensure_ascii=False)

    descriptor, temporal = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
            fichero.write(contenido)
            fichero.flush()
            os.fsync(fichero.fileno())
        os.chmod(temporal, FILE_MODE)
        os.replace(temporal, target)
    except BaseException:
        Path(temporal).unlink(missing_ok=True)
        raise


def read_json_record(path: Path, *, log_label: str) -> dict[str, object] | None:
    """Lee un registro. `None` si falta, es ilegible o no lleva nuestra marca.

    `log_label` nombra el registro en los avisos (`<label>_ilegible`,
    `<label>_ajeno`) para que el log diga de qué adaptador viene el fichero
    problemático sin que cada uno reimplemente la lectura.
    """
    try:
        datos = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError):
        logger.warning(f"{log_label}_ilegible", file=path.name)
        return None

    if not isinstance(datos, dict) or datos.get("managed_by") != MANAGED_BY:
        logger.warning(f"{log_label}_ajeno", file=path.name)
        return None

    return datos


def iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def str_or_none(value: object) -> str | None:
    return str(value) if value is not None else None


def datetime_or_none(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


def int_or_none(value: object) -> int | None:
    return None if value is None else int(str(value))
