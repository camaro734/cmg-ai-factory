"""Reglas puras del Command Runner.

Sin E/S, sin subprocesos, sin reloj: identificadores, plazos, comandos
bloqueados, capacidades exigidas y transiciones de estado. Todo lo que decide si
un comando puede ejecutarse vive aquí, para poder probarlo exhaustivamente sin
lanzar un solo proceso (ADR 0009).
"""

from __future__ import annotations

import hashlib
import re

from app.domain.entities.command_run import CommandRunId, CommandRunStatus
from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_command import CommandName

#: Longitud del hash incrustado en el identificador. No es un secreto.
HASH_LENGTH = 12

#: Plazos por comando, en segundos. Viven en el dominio y no en el catálogo:
#: `config/projects.yaml` se edita a mano, y un plazo es una decisión de
#: seguridad, no un dato del proyecto.
TIMEOUTS: dict[CommandName, int] = {
    CommandName.LINT: 120,
    CommandName.TYPECHECK: 120,
    CommandName.TEST: 300,
    CommandName.BUILD: 300,
    CommandName.COMPOSE_CONFIG: 120,
    CommandName.PREPARE_BACKEND: 300,
    CommandName.PREPARE_FRONTEND: 300,
}

#: Comandos declarados en el catálogo que el runner **no** ejecuta en v1.
#:
#: `compose_config` invoca `docker compose`, y hablar con el socket de Docker
#: equivale en la práctica a tener privilegios elevados sobre la máquina: un
#: contenedor puede montar el sistema de ficheros del anfitrión. Sigue declarado
#: en el catálogo porque es información verdadera sobre el proyecto; lo que no
#: es, es ejecutable desde aquí.
BLOCKED_COMMANDS: frozenset[CommandName] = frozenset({CommandName.COMPOSE_CONFIG})

BLOCKED_COMMAND_MESSAGE = (
    "El comando 'compose_config' no se ejecuta en esta versión: usa el socket de "
    "Docker, que equivale a privilegios elevados sobre la máquina. Sigue "
    "declarado en el catálogo como información del proyecto."
)

#: Capacidad que el proyecto debe declarar para poder ejecutar cada comando.
#:
#: Solo `test` exige una: `run_tests` ya existe y significa exactamente esto.
#: Para el resto no se inventa una capacidad nueva —estar declarado en
#: `allowed_commands` ya es la autorización—, porque una capacidad genérica
#: `run_commands` obligaría a tocar los tres proyectos del catálogo sin añadir
#: ninguna garantía que el catálogo no dé ya.
REQUIRED_CAPABILITY: dict[CommandName, Capability] = {
    CommandName.TEST: Capability.RUN_TESTS,
}

#: Comandos que necesitan alcanzar el registro de paquetes (PyPI, npm) para
#: instalar lo que declara el lockfile. Son la única excepción a que el proceso
#: hijo no sale a la red: el resto de comandos declarados (lint, typecheck,
#: test, build) siguen corriendo con `UV_OFFLINE`/`npm_config_offline`
#: activados (ver `SandboxedCommandExecutor._build_env`). La excepción está
#: acotada a estos dos nombres, no a una bandera libre que cualquier comando
#: pudiera pedir.
NETWORK_COMMANDS: frozenset[CommandName] = frozenset(
    {CommandName.PREPARE_BACKEND, CommandName.PREPARE_FRONTEND}
)

#: Transiciones permitidas. Los tres estados finales son terminales: sin cola ni
#: ejecución en segundo plano, una ejecución de comando que acabó, acabó.
ALLOWED_TRANSITIONS: dict[CommandRunStatus, frozenset[CommandRunStatus]] = {
    CommandRunStatus.RUNNING: frozenset(
        {
            CommandRunStatus.SUCCEEDED,
            CommandRunStatus.FAILED,
            CommandRunStatus.TIMED_OUT,
        }
    ),
    CommandRunStatus.SUCCEEDED: frozenset(),
    CommandRunStatus.FAILED: frozenset(),
    CommandRunStatus.TIMED_OUT: frozenset(),
}


def can_transition(origen: CommandRunStatus, destino: CommandRunStatus) -> bool:
    return destino in ALLOWED_TRANSITIONS[origen]


def _slug(value: str) -> str:
    limpio = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return limpio or "command"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def build_command_run_id(run_request_id: str, command_name: CommandName) -> CommandRunId:
    """Identificador determinista, función del `run_request_id` y del comando.

    El `run_request_id` lo aporta quien llama y es **obligatorio**. La unicidad
    del identificador es la defensa real contra duplicados —la arbitra el sistema
    de ficheros, con `O_EXCL`—, así que volver a lanzar un comando exige un
    `run_request_id` nuevo: un relanzamiento es siempre una decisión explícita y
    queda registrado aparte, nunca sobrescribe el resultado anterior.
    """
    return CommandRunId(f"run--{_slug(command_name.value)}--{_digest(run_request_id)}")


def timeout_for(command_name: CommandName) -> int:
    return TIMEOUTS[command_name]


def is_blocked(command_name: CommandName) -> bool:
    return command_name in BLOCKED_COMMANDS


def required_capability(command_name: CommandName) -> Capability | None:
    return REQUIRED_CAPABILITY.get(command_name)


def requires_network(command_name: CommandName) -> bool:
    return command_name in NETWORK_COMMANDS


def status_for(exit_code: int | None, timed_out: bool) -> CommandRunStatus:
    """Estado final a partir de cómo terminó el proceso.

    Un proceso interrumpido por plazo no aporta código de salida propio: el que
    devolvería el sistema es el de la señal, y guardarlo haría creer que el
    comando terminó por su cuenta.
    """
    if timed_out:
        return CommandRunStatus.TIMED_OUT
    if exit_code == 0:
        return CommandRunStatus.SUCCEEDED
    return CommandRunStatus.FAILED
