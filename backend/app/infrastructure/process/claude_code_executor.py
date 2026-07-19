"""Ejecución de Claude Code. **El único módulo del slice que lanza el agente.**

Cinco defensas, todas visibles de un vistazo:

1. **Nunca hay shell.** `shell=False` explícito y `argv` como lista, construido
   en `domain/services/agent_target.py` a partir de constantes. No se construye
   ninguna cadena de comando en ningún punto de este fichero, así que no hay nada
   que inyectar.
2. **Entorno construido desde cero.** El entorno del proceso servidor no se
   copia: se parte de un diccionario vacío y se añade una lista explícita. Lo que
   no está en `_build_env` no llega al proceso hijo — y ahí no están
   `AFA_API_KEYS`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GITHUB_TOKEN` ni
   `SSH_AUTH_SOCK`.
3. **Sesión propia.** `start_new_session=True` pone al hijo en su propio grupo de
   procesos. Sin eso, vencido el plazo se mataría solo al hijo directo y los
   procesos que Claude Code lanza por debajo seguirían vivos.
4. **El prompt va por stdin**, nunca en `argv`: lo que va en `argv` es visible en
   `ps` para cualquier proceso de la máquina, y el prompt incrusta la descripción
   de la tarea.
5. **Salida acotada al leerla.** stdout y stderr van a ficheros temporales, no a
   memoria. De cada flujo se leen 32 KiB de cabecera y 32 KiB de cola, y el resto
   se descarta sin llegar a cargarse.

Lo que este adaptador **no** hace: redactar. La salida que devuelve está acotada
pero cruda, y `RawAgentResult` lo dice en su docstring. La redacción vive en
`domain/services/output_safety.py`, que es puro y se prueba aparte.

### Credencial

**No se pasa ninguna credencial por el entorno.** Claude Code se autentica con la
sesión OAuth que vive en `CLAUDE_CONFIG_DIR`, un directorio propio de la fábrica
preparado a mano una sola vez. Este módulo **no copia nada desde `~/.claude`** y
no conoce ningún secreto.

Si la sesión no está preparada, Claude Code termina con error: el `AgentRun`
queda en `failed` y hacia fuera va un mensaje genérico, sin rutas ni detalles de
la credencial. Es el fallo seguro que exige el ADR 0010.

### Sobre la red

**No hay aislamiento de red, y aquí es más grave que en el Command Runner.**
Claude Code *tiene* que hablar con la API de Anthropic, así que ni siquiera caben
los ajustes cooperativos (`UV_OFFLINE`, `npm_config_offline`) que allí reducían el
riesgo. Lo único que se blinda es git: `GIT_SSH_COMMAND=false` hace que un
`git push` desde el workspace **falle en lugar de conectarse**. El aislamiento
real —contenedor o namespace— es un hito posterior. Ver ADR 0010.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import IO

from app.core.logging import get_logger
from app.domain.ports.agent_executor import (
    AgentExecutor,
    AgentInvocation,
    RawAgentResult,
)

logger = get_logger(__name__)

#: Lo que se lee de cada extremo de cada flujo. El resto se descarta sin cargarlo.
READ_CAP_BYTES = 32 * 1024

#: Margen entre el SIGTERM y el SIGKILL al grupo de procesos.
GRACE_SECONDS = 5

HOME_MODE = 0o700

#: Mensaje único para cualquier fallo de arranque. **No distingue** entre binario
#: ausente, sin permisos de ejecución o sesión sin autenticar: decir cuál es
#: revelaría el estado de la credencial y la disposición del disco. El detalle
#: —solo el tipo de excepción, nunca la ruta— se queda en el log del servidor.
START_FAILURE_MESSAGE = (
    "No se ha podido iniciar el agente. Comprueba con un administrador que la "
    "herramienta está instalada y su sesión preparada."
)


class ClaudeCodeExecutor(AgentExecutor):
    """Ejecutor de Claude Code con entorno mínimo y plazo obligatorio.

    `home` y `config_dir` vienen de la configuración validada al arrancar, no del
    entorno del proceso servidor. El binario llega dentro del `argv`, que lo
    construye el dominio a partir de la ruta absoluta ya validada.
    """

    def __init__(self, path: str, home: Path, config_dir: Path) -> None:
        self._path = path
        self._home = home
        self._config_dir = config_dir

    def run(self, invocation: AgentInvocation) -> RawAgentResult:
        entorno = self._build_env()
        inicio = time.monotonic()

        # Ficheros temporales, no tuberías en memoria: un agente verboso puede
        # escribir mucho, y `communicate()` se lo traería todo al backend.
        with tempfile.TemporaryFile() as salida, tempfile.TemporaryFile() as errores:
            try:
                proceso = subprocess.Popen(  # noqa: S603 - argv de constantes, sin shell
                    list(invocation.argv),
                    cwd=invocation.cwd,
                    # El prompt entra por aquí, no por argv.
                    stdin=subprocess.PIPE,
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
                # Ni la ruta del binario ni el mensaje del sistema: solo el tipo.
                logger.warning("agente_no_iniciado", error=type(exc).__name__)
                return RawAgentResult(
                    exit_code=None,
                    timed_out=False,
                    stdout="",
                    stderr=START_FAILURE_MESSAGE,
                    duration_ms=_elapsed_ms(inicio),
                    started=False,
                )

            self._write_prompt(proceso, invocation.prompt)
            codigo, vencido = self._wait(proceso, invocation.timeout_seconds)

            return RawAgentResult(
                exit_code=codigo,
                timed_out=vencido,
                stdout=_read_capped(salida),
                stderr=_read_capped(errores),
                duration_ms=_elapsed_ms(inicio),
            )

    # --- Interno ------------------------------------------------------------

    @staticmethod
    def _write_prompt(proceso: subprocess.Popen[bytes], prompt: str) -> None:
        """Entrega el prompt y **cierra stdin**.

        Cerrar es obligatorio: sin EOF, un proceso que lee su entrada hasta el
        final se quedaría esperando para siempre y el plazo sería la única forma
        de terminarlo.
        """
        if proceso.stdin is None:  # pragma: no cover - Popen con PIPE siempre lo da
            return
        try:
            proceso.stdin.write(prompt.encode("utf-8"))
        except (BrokenPipeError, OSError) as exc:
            # El agente murió antes de leer. No es un fallo nuestro: se deja que
            # el desenlace lo determine su código de salida.
            logger.warning("prompt_no_entregado", error=type(exc).__name__)
        finally:
            # Cerrar sobre una tubería ya rota es normal si el agente murió antes.
            with contextlib.suppress(OSError):
                proceso.stdin.close()

    def _build_env(self) -> dict[str, str]:
        """Entorno mínimo, construido desde cero.

        **Nunca se copia el entorno del servidor.** Si esta función empezara
        copiándolo, las claves de la plataforma (`AFA_API_KEYS`), las de los
        proveedores de LLM y el agente SSH del usuario llegarían al proceso hijo,
        y bastaría con que el agente imprimiera su entorno para verlas.

        Añadir una variable aquí es una decisión de seguridad, y hay un test que
        compara el diccionario completo con la lista esperada: crecer sin
        justificarlo rompe la suite.

        No se declara **ninguna** variable de credencial. La autenticación de
        Claude Code sale de `CLAUDE_CONFIG_DIR`, no del entorno.
        """
        self._home.mkdir(parents=True, exist_ok=True, mode=HOME_MODE)

        return {
            # PATH de configuración validada, no el del proceso servidor y nunca
            # `os.defpath`: ese empieza por ':' , que significa el directorio
            # actual — es decir, el workspace donde el agente acaba de escribir.
            # El binario del agente NO se resuelve por aquí: llega como ruta
            # absoluta ya validada dentro del argv.
            "PATH": self._path,
            # HOME propio: las herramientas necesitan dónde escribir cachés, y no
            # debe ser el del usuario (donde viven ~/.ssh y ~/.config).
            "HOME": str(self._home),
            # Aquí vive la sesión OAuth, preparada a mano. Ver ADR 0010.
            "CLAUDE_CONFIG_DIR": str(self._config_dir),
            # Reduce el tráfico que no hace falta para la tarea.
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            # Salida estable y sin adornos: los códigos de color ANSI ensucian el
            # resumen y complican redactarlo.
            "CI": "1",
            "NO_COLOR": "1",
            "TERM": "dumb",
            # Si algo intentara salir por SSH o pedir credenciales, falla en vez
            # de conectarse o de quedarse esperando una contraseña. Es lo que
            # hace que un `git push` desde el workspace no llegue a ninguna parte.
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "GIT_SSH_COMMAND": "false",
            "GIT_OPTIONAL_LOCKS": "0",
        }

    @staticmethod
    def _wait(proceso: subprocess.Popen[bytes], timeout: int) -> tuple[int | None, bool]:
        """Espera al proceso. Si vence el plazo, mata el **grupo** entero."""
        try:
            return proceso.wait(timeout=timeout), False
        except subprocess.TimeoutExpired:
            logger.warning("agente_vencido", timeout_seconds=timeout)

        _kill_group(proceso, signal.SIGTERM)
        try:
            proceso.wait(timeout=GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            _kill_group(proceso, signal.SIGKILL)
            # Sin plazo: tras SIGKILL el núcleo no deja opción a resistirse.
            proceso.wait()

        # El código que devolvería ahora es el de la señal, no del agente: se
        # descarta a propósito (ver `agent_run_rules.status_for`).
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

    La cola importa: el resumen final del agente —y el error, si lo hubo— está en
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
