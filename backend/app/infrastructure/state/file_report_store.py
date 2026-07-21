"""Almacén de informes del revisor en ficheros (ADR 0014).

Un fichero markdown por ejecución en el directorio de informes, nombrado con el
`execution_id` (que ya rechaza barras y puntos: no puede escapar del directorio).
Mismas garantías que los registros JSON de la fábrica: directorio `0700`,
ficheros `0600`, escritura atómica (temporal en el mismo directorio + `os.replace`).

Devuelve la **ruta relativa** —solo el nombre del fichero—, nunca la absoluta:
quien la persiste en el registro del pipeline no debe filtrar dónde vive el
directorio en la máquina.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from app.domain.ports.report_store import ReportStore

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class FileReportStore(ReportStore):
    def __init__(self, root: Path) -> None:
        # Construir el almacén no toca el disco: el directorio se crea al primer
        # guardado, igual que el resto de almacenes de la fábrica.
        self._root = root

    def save_report(self, *, execution_id: str, markdown: str) -> str:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        nombre = f"{execution_id}.md"

        descriptor, temporal = tempfile.mkstemp(dir=self._root, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                fichero.write(markdown)
                fichero.flush()
                os.fsync(fichero.fileno())
            os.chmod(temporal, FILE_MODE)
            os.replace(temporal, self._root / nombre)
        except BaseException:
            Path(temporal).unlink(missing_ok=True)
            raise

        return nombre
