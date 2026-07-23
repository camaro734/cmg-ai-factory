"""Reglas puras del Claude Code Adapter.

Sin E/S, sin subprocesos, sin reloj: identificador, transiciones, desenlace y
avisos. Todo lo que decide si una ejecución de agente puede avanzar vive aquí,
para poder probarlo exhaustivamente sin lanzar un solo proceso.
"""

from __future__ import annotations

import hashlib
import json

from app.domain.entities.agent_run import AgentRunId, AgentRunStatus, WorkspaceChanges
from app.domain.entities.project_capabilities import Capability

#: Longitud del hash incrustado en el identificador. No es un secreto: existe
#: para que dos peticiones distintas no colisionen en el mismo fichero.
HASH_LENGTH = 12

#: Parte legible del identificador. Es una constante y no un valor derivado del
#: cliente: en v1 el único agente es Claude Code, y el slug lo dice.
AGENT_SLUG = "claude"

#: Modificar ficheros por cuenta de un agente es exactamente lo que significa
#: `modify_code`. No se inventa una capacidad nueva: la que existe ya expresa
#: esto, y exigir otra obligaría a tocar los tres proyectos sin añadir garantía.
REQUIRED_CAPABILITY = Capability.MODIFY_CODE

#: El proveedor del modelo debe ser este. El catálogo puede declarar otros para
#: otros roles; este adaptador solo sabe lanzar Claude Code.
REQUIRED_PROVIDER = "anthropic"

#: Transiciones permitidas. Lo que no está aquí, no ocurre. Los tres desenlaces
#: son terminales: relanzar exige un `agent_run_request_id` nuevo.
ALLOWED_TRANSITIONS: dict[AgentRunStatus, frozenset[AgentRunStatus]] = {
    AgentRunStatus.RUNNING: frozenset(
        {
            AgentRunStatus.SUCCEEDED,
            AgentRunStatus.FAILED,
            AgentRunStatus.TIMED_OUT,
        }
    ),
    AgentRunStatus.SUCCEEDED: frozenset(),
    AgentRunStatus.FAILED: frozenset(),
    AgentRunStatus.TIMED_OUT: frozenset(),
}

BLOCKED_COMMAND_MESSAGE = "El agente no puede ejecutarse sobre este proyecto en esta versión."

NO_CHANGES_WARNING = (
    "El agente terminó correctamente pero no dejó ningún cambio en el workspace. "
    "Revisa el resumen antes de dar la tarea por hecha."
)

TIMED_OUT_WARNING = (
    "El agente se interrumpió por plazo. Puede haber dejado cambios a medias en "
    "el workspace: revísalos antes de continuar."
)

FAILED_WITH_CHANGES_WARNING = (
    "El agente terminó con error pero dejó cambios en el workspace. No se ha "
    "deshecho nada: revísalos antes de continuar."
)


def can_transition(origen: AgentRunStatus, destino: AgentRunStatus) -> bool:
    return destino in ALLOWED_TRANSITIONS[origen]


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def build_agent_run_id(agent_run_request_id: str) -> AgentRunId:
    """Identificador determinista, función **solo** del `agent_run_request_id`.

    Igual que en los ADR 0008 y 0009: la unicidad del identificador es la defensa
    real contra duplicados, así que no puede depender de nada más. Que el slug
    sea constante es deliberado — no hay un segundo agente del que distinguirlo.
    """
    return AgentRunId(f"arun--{AGENT_SLUG}--{_digest(agent_run_request_id)}")


def prompt_digest(prompt: str) -> str:
    """Huella del prompt, para correlacionar sin almacenar el texto.

    Se usa el digest completo, no el corto de los identificadores: aquí no hay
    que meterlo en un nombre de fichero, y una huella corta de un texto largo
    invita a colisiones que harían inútil la correlación.
    """
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def status_for(exit_code: int | None, timed_out: bool) -> AgentRunStatus:
    """Desenlace a partir de lo que devolvió el proceso.

    El plazo manda sobre el código de salida: un proceso al que hemos matado
    devuelve algo, y ese algo no significa nada sobre el trabajo del agente.
    """
    if timed_out:
        return AgentRunStatus.TIMED_OUT
    if exit_code == 0:
        return AgentRunStatus.SUCCEEDED
    return AgentRunStatus.FAILED


def indicates_usage_limit(output: str) -> bool:
    """True si la salida del agente delata un límite de uso del proveedor (429).

    Claude Code, al chocar con el límite de la sesión, no revienta con un error de
    proceso: termina con código distinto de cero y emite un resultado JSON con
    `api_error_status: 429` (y un mensaje del tipo "You've hit your session
    limit"). Para la fábrica eso es un `FAILED` más, indistinguible de un fallo
    real del cambio, y el desenlace genérico ("revisa la ejecución de agente")
    manda a depurar algo que solo hay que reintentar más tarde.

    Esta función mira la salida —ya acotada y redactada— y reconoce esa condición
    para que quien orquesta pueda escribir un desenlace honesto. Es pura y
    tolerante: intenta leer cada línea como JSON (que es lo que emite el agente) y,
    si no lo consigue, cae a un reconocimiento por subcadena. Nunca lanza.
    """
    if not output:
        return False

    for linea in output.splitlines():
        recorte = linea.strip()
        if not recorte:
            continue
        try:
            objeto = json.loads(recorte)
        except (ValueError, TypeError):
            continue
        if not isinstance(objeto, dict):
            continue
        if objeto.get("api_error_status") == 429:
            return True
        resultado = objeto.get("result")
        if isinstance(resultado, str) and _mentions_usage_limit(resultado):
            return True

    # Salida no-JSON (o truncada por el medio): último recurso por subcadena.
    return '"api_error_status":429' in output.replace(" ", "") or _mentions_usage_limit(output)


def _mentions_usage_limit(texto: str) -> bool:
    minusculas = texto.lower()
    return "session limit" in minusculas or "usage limit" in minusculas


def warnings_for(status: AgentRunStatus, changes: WorkspaceChanges | None) -> tuple[str, ...]:
    """Avisos de un desenlace. Sin efectos: solo informa.

    Los tres casos que merecen que alguien mire: terminó bien sin hacer nada,
    se quedó a medias por plazo, o falló habiendo tocado ficheros.
    """
    avisos: list[str] = []

    if status is AgentRunStatus.SUCCEEDED and changes is not None and changes.is_empty:
        avisos.append(NO_CHANGES_WARNING)

    if status is AgentRunStatus.TIMED_OUT:
        avisos.append(TIMED_OUT_WARNING)

    if status is AgentRunStatus.FAILED and changes is not None and not changes.is_empty:
        avisos.append(FAILED_WITH_CHANGES_WARNING)

    return tuple(avisos)
