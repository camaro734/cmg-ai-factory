"""Puerto de ejecución de un agente de código.

El dominio describe **qué** se ejecuta: un `argv` ya construido por reglas
nuestras, un directorio ya comprobado dentro del workspace, un plazo y el prompt.
No sabe —ni debe saber— que detrás hay un `subprocess`: eso vive en
`infrastructure/process/`.

Deliberadamente **no hay** parámetro de shell, ni de comando como cadena, ni de
entorno, ni de variables extra. Un puerto que aceptara un entorno permitiría
colar credenciales desde una capa superior, y un puerto que aceptara una cadena
permitiría inyección aunque el adaptador fuese perfecto. La forma del puerto es
la primera defensa (ADR 0010).

**El prompt es un campo aparte, y no forma parte del `argv`.** Va por la entrada
estándar del proceso: lo que se pasa en `argv` es visible en `ps` para cualquier
proceso de la máquina, y el prompt incrusta la descripción de la tarea.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AgentInvocation:
    """Lo que se ejecuta. `argv` sale de nuestras reglas, `cwd` está ya validado."""

    argv: tuple[str, ...]
    cwd: Path
    timeout_seconds: int
    #: Se entrega por stdin, nunca como argumento. Ver el docstring del módulo.
    prompt: str


@dataclass(frozen=True, slots=True)
class RawAgentResult:
    """Resultado crudo: **acotado en tamaño, pero todavía sin redactar**.

    Nadie debe devolver esto por HTTP ni guardarlo: pasa antes por
    `domain/services/output_safety.safe_output`. La salida de un agente puede
    traer rutas absolutas del workspace en cuanto mencione un fichero.

    `exit_code` es None cuando el proceso no llegó a terminar por su cuenta: se
    interrumpió por plazo, o no se pudo lanzar siquiera.
    """

    exit_code: int | None
    timed_out: bool
    stdout: str
    stderr: str
    duration_ms: int
    started: bool = True


class AgentExecutor(ABC):
    @abstractmethod
    def run(self, invocation: AgentInvocation) -> RawAgentResult:
        """Ejecuta el agente y devuelve su resultado.

        No lanza porque el agente falle: un código de salida distinto de cero es
        un resultado, no un error de la plataforma. Tampoco lanza si el binario
        no está instalado o la sesión no está autenticada: devuelve un resultado
        con `started=False` y un mensaje genérico, para que el fallo sea seguro y
        no revele rutas ni el estado de la credencial.
        """
