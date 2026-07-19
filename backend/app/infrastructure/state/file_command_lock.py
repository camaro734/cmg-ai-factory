"""Bloqueo exclusivo por ejecución, mediante un fichero. Sin base de datos.

Un fichero por ejecución en `/opt/cmg-ai-factory/state/locks/<execution_id>.lock`.

La exclusividad la arbitra el sistema de ficheros con `O_CREAT | O_EXCL`, no una
comprobación previa que otra petición pueda adelantar: entre un `exists()` y un
`open()` cabe perfectamente otra petición.

**Contenido**: PID y fecha de inicio, y nada más. Sin rutas, sin identidad de
quien llama, sin nada que se parezca a un secreto. Solo sirve para que una
persona que encuentre un bloqueo colgado sepa a qué proceso mirar.

**Bloqueo huérfano**: si el proceso muere sin liberar, el fichero queda. En v1
**no se borra automáticamente**, ni siquiera comprobando si el PID sigue vivo:
un PID se reutiliza, y borrar el bloqueo de un comando que en realidad sigue
corriendo es exactamente el fallo que el bloqueo existe para evitar. El mensaje
de conflicto dice qué hacer, y decide una persona. Mismo criterio que los
registros huérfanos del ADR 0007.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.ports.command_lock import CommandLock, LockNotAvailableError

logger = get_logger(__name__)

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class FileCommandLock(CommandLock):
    def __init__(self, root: Path) -> None:
        # Igual que los registros: construir el objeto no toca el disco.
        self._root = root

    @contextmanager
    def hold(self, key: str) -> Iterator[None]:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        destino = self._path_for(key)

        try:
            descriptor = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE)
        except FileExistsError as exc:
            raise LockNotAvailableError(key) from exc

        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as fichero:
                # Ni rutas ni identidades: solo lo justo para diagnosticar.
                fichero.write(f"pid={os.getpid()}\nstarted_at={datetime.now(UTC).isoformat()}\n")
            yield
        finally:
            # Se libera pase lo que pase: fallo del comando, plazo vencido o
            # excepción. Un bloqueo que solo se suelta en el camino feliz no es
            # un bloqueo, es una fuga.
            try:
                destino.unlink(missing_ok=True)
            except OSError:
                logger.error("bloqueo_no_liberado", key=key)

    def _path_for(self, key: str) -> Path:
        # La clave es un execution_id, que ya rechaza barras y puntos: no puede
        # escapar del directorio. El sufijo se añade aquí, no viene de fuera.
        return self._root / f"{key}.lock"
