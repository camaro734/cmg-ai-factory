"""Lo común de los ejecutores de procesos de la fábrica.

`SandboxedCommandExecutor` y `ClaudeCodeExecutor` lanzan procesos con las mismas
garantías —grupo de procesos propio, plazo con SIGTERM y luego SIGKILL al grupo
entero, y salida acotada leyendo cabeza y cola de un fichero temporal— y antes
cada uno copiaba estas funciones línea a línea. Aquí viven una sola vez; qué
entorno se construye, qué entra por stdin y qué se hace con la salida sigue
siendo asunto de cada ejecutor.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import IO

from app.core.logging import get_logger

logger = get_logger(__name__)

#: Lo que se lee de cada extremo de cada flujo. El resto se descarta sin cargarlo.
READ_CAP_BYTES = 32 * 1024

#: Margen entre el SIGTERM y el SIGKILL al grupo de procesos. Suficiente para
#: que un pytest cierre sus ficheros, corto para que nada se quede colgado.
GRACE_SECONDS = 5


def wait_or_kill_group(
    proceso: subprocess.Popen[bytes], timeout: int, *, timeout_event: str
) -> tuple[int | None, bool]:
    """Espera al proceso. Si vence el plazo, mata el **grupo** entero.

    `timeout_event` es el nombre del aviso en el log (`comando_vencido`,
    `agente_vencido`): cada ejecutor conserva el suyo.
    """
    try:
        return proceso.wait(timeout=timeout), False
    except subprocess.TimeoutExpired:
        logger.warning(timeout_event, timeout_seconds=timeout)

    kill_group(proceso, signal.SIGTERM)
    try:
        proceso.wait(timeout=GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        kill_group(proceso, signal.SIGKILL)
        # Sin plazo: tras SIGKILL el núcleo no deja opción a resistirse.
        proceso.wait()

    # El código que devolvería ahora es el de la señal, no del proceso: se
    # descarta a propósito (ver `*_run_rules.status_for`).
    return None, True


def kill_group(proceso: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    """Señal a todo el grupo de procesos, no solo al hijo directo."""
    try:
        os.killpg(os.getpgid(proceso.pid), sig)
    except (ProcessLookupError, PermissionError, OSError) as exc:
        # Ya había terminado, o el grupo desapareció entre medias.
        logger.warning("grupo_de_procesos_no_señalizado", error=type(exc).__name__)


def read_capped(fichero: IO[bytes]) -> str:
    """Cabeza y cola de un fichero temporal, sin cargarlo entero en memoria.

    La cola importa: el error de un `pytest` o de un `build` —o el resumen final
    del agente— está casi siempre en las últimas líneas, y quedarse solo con el
    principio dejaría fuera justo lo que hay que leer.
    """
    fichero.seek(0, os.SEEK_END)
    total = fichero.tell()

    fichero.seek(0)
    if total <= 2 * READ_CAP_BYTES:
        return fichero.read().decode("utf-8", errors="replace")

    cabeza = fichero.read(READ_CAP_BYTES)
    fichero.seek(total - READ_CAP_BYTES)
    cola = fichero.read(READ_CAP_BYTES)
    omitidos = total - 2 * READ_CAP_BYTES

    return (
        cabeza.decode("utf-8", errors="replace")
        + f"\n[... {omitidos} bytes omitidos ...]\n"
        + cola.decode("utf-8", errors="replace")
    )


def elapsed_ms(inicio: float) -> int:
    return int((time.monotonic() - inicio) * 1000)
