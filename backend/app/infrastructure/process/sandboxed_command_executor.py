"""Ejecución de comandos del catálogo. **El único módulo que lanza procesos.**

Cuatro defensas, todas visibles de un vistazo:

1. **Nunca hay shell.** `shell=False` explícito y `argv` como lista. No se
   construye ninguna cadena de comando en ningún punto de este fichero, así que
   no hay nada que inyectar. El `argv` viene del catálogo, ya validado por
   `command_policy`, y `cwd` viene ya comprobado dentro del workspace.
2. **Entorno construido desde cero.** El entorno del proceso servidor no se
   copia: se parte de un diccionario vacío y se añade una lista explícita. Lo
   que no está en
   `_build_env` no llega al proceso hijo — y ahí no están `AFA_API_KEYS`, ni las
   claves de proveedores, ni `SSH_AUTH_SOCK`, ni nada del usuario.
3. **Sesión propia.** `start_new_session=True` pone al hijo en su propio grupo de
   procesos. Sin eso, vencido el plazo se mataría solo al hijo directo y los
   nietos —el `pytest` que lanza `uv`, el `next build` que lanza `npm`— seguirían
   vivos consumiendo la máquina.
4. **Salida acotada al leerla.** stdout y stderr van a ficheros temporales, no a
   memoria: `communicate()` sobre un `build` verboso puede traerse cientos de
   megabytes al backend. De cada flujo se leen 32 KiB de cabecera y 32 KiB de
   cola, y el resto se descarta sin llegar a cargarse.

Lo que este adaptador **no** hace: redactar. La salida que devuelve está acotada
pero cruda, y `RawCommandResult` lo dice en su docstring. La redacción vive en
`domain/services/output_safety.py`, que es puro y se prueba aparte.

### Sobre la red

`UV_OFFLINE`, `npm_config_offline` y las tres variables de git reducen el riesgo
de que un comando salga a internet, pero **no son aislamiento**: son ajustes
cooperativos que una herramienta puede ignorar y que no impiden que, por ejemplo,
un `postinstall` invoque un cliente HTTP. El aislamiento real —contenedor o
namespace de red— es un hito posterior. Ver ADR 0009.
"""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import IO

from app.core.logging import get_logger
from app.domain.ports.command_executor import (
    CommandExecutor,
    CommandInvocation,
    RawCommandResult,
)

logger = get_logger(__name__)

#: Lo que se lee de cada extremo de cada flujo. El resto se descarta sin cargarlo.
READ_CAP_BYTES = 32 * 1024

#: Margen entre el SIGTERM y el SIGKILL al grupo de procesos. Suficiente para
#: que un pytest cierre sus ficheros, corto para que nada se quede colgado.
GRACE_SECONDS = 5

HOME_MODE = 0o700

START_FAILURE_MESSAGE = (
    "No se ha podido iniciar el comando. Comprueba que la herramienta está "
    "instalada y accesible desde el PATH configurado para la fábrica."
)


class SandboxedCommandExecutor(CommandExecutor):
    """Ejecutor con entorno mínimo y plazo obligatorio.

    `path` y `home` vienen de la configuración validada al arrancar, no del
    entorno del proceso servidor.
    """

    def __init__(self, path: str, home: Path) -> None:
        self._path = path
        self._home = home

    def run(self, invocation: CommandInvocation) -> RawCommandResult:
        entorno = self._build_env(allow_network=invocation.network)
        inicio = time.monotonic()

        # Ficheros temporales, no tuberías en memoria. Se borran solos al
        # cerrarse, también si salta una excepción.
        with tempfile.TemporaryFile() as salida, tempfile.TemporaryFile() as errores:
            try:
                proceso = subprocess.Popen(  # noqa: S603 - argv del catálogo, sin shell
                    list(invocation.argv),
                    cwd=invocation.cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=salida,
                    stderr=errores,
                    env=entorno,
                    shell=False,
                    # Grupo de procesos propio: al vencer el plazo se mata el
                    # árbol entero, no solo el hijo directo.
                    start_new_session=True,
                    close_fds=True,
                )
            except OSError as exc:
                logger.warning(
                    "comando_no_iniciado",
                    binary=invocation.argv[0],
                    error=type(exc).__name__,
                )
                return RawCommandResult(
                    exit_code=None,
                    timed_out=False,
                    stdout="",
                    stderr=START_FAILURE_MESSAGE,
                    duration_ms=_elapsed_ms(inicio),
                    started=False,
                )

            codigo, vencido = self._wait(proceso, invocation.timeout_seconds)

            return RawCommandResult(
                exit_code=codigo,
                timed_out=vencido,
                stdout=_read_capped(salida),
                stderr=_read_capped(errores),
                duration_ms=_elapsed_ms(inicio),
            )

    # --- Interno ------------------------------------------------------------

    def _build_env(self, *, allow_network: bool = False) -> dict[str, str]:
        """Entorno mínimo, construido desde cero.

        **Nunca se copia el entorno del servidor.** Si esta función empezara
        copiándolo, las claves de la plataforma (`AFA_API_KEYS`), las de los
        proveedores de LLM y el agente SSH del usuario llegarían al proceso
        hijo, y bastaría con que un test imprimiera su entorno para verlas.

        Añadir una variable aquí es una decisión de seguridad, y hay un test que
        compara el diccionario completo con la lista esperada: crecer sin
        justificarlo rompe la suite.

        `allow_network` quita `UV_OFFLINE`, `UV_NO_SYNC` y `npm_config_offline`:
        nada más. Las variables de aislamiento de git y de identidad del proceso
        (`HOME`, `PATH`, `GIT_SSH_COMMAND`...) están presentes siempre, con o sin
        red: la excepción es estrictamente "puede alcanzar el registro de
        paquetes para instalar dependencias", no "sin restricciones". Por
        defecto es `False`, así que el entorno de siempre no cambia para nadie
        que no pida explícitamente lo contrario.
        """
        self._home.mkdir(parents=True, exist_ok=True, mode=HOME_MODE)

        entorno = {
            # PATH de configuración validada, no el del proceso servidor.
            "PATH": self._path,
            # HOME propio: las herramientas necesitan dónde escribir cachés, y no
            # debe ser el del usuario (donde vive ~/.ssh y ~/.config).
            "HOME": str(self._home),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            # Salida estable y sin adornos: los códigos de color ANSI ensucian
            # el resumen y complican redactarlo.
            "CI": "1",
            "NO_COLOR": "1",
            "TERM": "dumb",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            # Si algo intentara salir por SSH o pedir credenciales, falla en vez
            # de conectarse o de quedarse esperando una contraseña. Se mantiene
            # también con `allow_network`: la excepción es para el registro de
            # paquetes, no para git.
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "GIT_SSH_COMMAND": "false",
            "GIT_OPTIONAL_LOCKS": "0",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "npm_config_update_notifier": "false",
        }

        if not allow_network:
            # Cooperativo, no aislamiento: reduce la salida a red de las
            # herramientas que lo respetan. Ver el docstring del módulo.
            entorno["UV_OFFLINE"] = "1"
            entorno["UV_NO_SYNC"] = "1"
            entorno["npm_config_offline"] = "true"

        return entorno

    @staticmethod
    def _wait(proceso: subprocess.Popen[bytes], timeout: int) -> tuple[int | None, bool]:
        """Espera al proceso. Si vence el plazo, mata el **grupo** entero."""
        try:
            return proceso.wait(timeout=timeout), False
        except subprocess.TimeoutExpired:
            logger.warning("comando_vencido", timeout_seconds=timeout)

        _kill_group(proceso, signal.SIGTERM)
        try:
            proceso.wait(timeout=GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            _kill_group(proceso, signal.SIGKILL)
            # Sin plazo: tras SIGKILL el núcleo no deja opción a resistirse.
            proceso.wait()

        # El código que devolvería ahora es el de la señal, no del comando: se
        # descarta a propósito (ver `command_run_rules.status_for`).
        return None, True


def _kill_group(proceso: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    """Señal a todo el grupo de procesos, no solo al hijo directo."""
    try:
        os.killpg(os.getpgid(proceso.pid), sig)
    except (ProcessLookupError, PermissionError, OSError) as exc:
        # Ya había terminado, o el grupo desapareció entre medias.
        logger.warning("grupo_de_procesos_no_señalizado", error=type(exc).__name__)


def _read_capped(fichero: IO[bytes]) -> str:
    """Cabeza y cola de un fichero temporal, sin cargarlo entero en memoria.

    La cola importa: el error de un `pytest` o de un `build` está casi siempre en
    las últimas líneas, y quedarse solo con el principio dejaría fuera justo lo
    que hay que leer.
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


def _elapsed_ms(inicio: float) -> int:
    return int((time.monotonic() - inicio) * 1000)
