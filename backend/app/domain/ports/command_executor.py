"""Puerto de ejecución de comandos del catálogo.

El dominio describe **qué** se ejecuta: un `argv` ya validado, un directorio de
trabajo ya comprobado y un plazo. No sabe —ni debe saber— que detrás hay un
`subprocess`: eso vive en `infrastructure/process/`.

Deliberadamente **no hay** parámetro de shell, ni de comando como cadena, ni de
entorno. Un puerto que aceptara una cadena permitiría inyección aunque el
adaptador fuese perfecto, y un puerto que aceptara un entorno permitiría colar
credenciales desde una capa superior. La forma del puerto es la primera defensa.

La única excepción es `network`, y es deliberadamente estrecha: un booleano, no
un valor. No transporta ninguna variable de entorno ni credencial; solo le dice
al adaptador qué diccionario de entorno —ya construido desde cero, ya sin
secretos— usar (ver `command_run_rules.requires_network` y
`SandboxedCommandExecutor._build_env`). Sirve para los dos únicos comandos que
necesitan alcanzar el registro de paquetes para instalar dependencias
('prepare_backend', 'prepare_frontend'); todo lo demás sigue sin salir a la red.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class CommandInvocation:
    """Lo que se ejecuta. `argv` sale del catálogo, `cwd` está ya validado."""

    argv: tuple[str, ...]
    cwd: Path
    timeout_seconds: int
    #: Ver el docstring del módulo: la única excepción a "sin red", y acotada a
    #: los comandos de preparación de dependencias.
    network: bool = False


@dataclass(frozen=True, slots=True)
class RawCommandResult:
    """Resultado crudo: **acotado en tamaño, pero todavía sin redactar**.

    Nadie debe devolver esto por HTTP ni guardarlo: pasa antes por
    `domain/services/output_safety.safe_output`.

    `exit_code` es None cuando el proceso no llegó a terminar por su cuenta: se
    interrumpió por plazo, o no se pudo lanzar siquiera.
    """

    exit_code: int | None
    timed_out: bool
    stdout: str
    stderr: str
    duration_ms: int
    started: bool = True


class CommandExecutor(ABC):
    @abstractmethod
    def run(self, invocation: CommandInvocation) -> RawCommandResult:
        """Ejecuta el comando y devuelve su resultado.

        No lanza por que el comando falle: un código de salida distinto de cero
        es un resultado, no un error de la plataforma.
        """
