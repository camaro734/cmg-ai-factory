"""Reglas puras de qué verificaciones se ejecutan antes de una entrega.

La entrega no inventa comandos: solo ejecuta los que `config/projects.yaml` ya
declara para el proyecto (ADR 0006) y que el Command Runner no tiene bloqueados
(ADR 0009). No hay comando libre, ni argumento añadido, ni un comando nuevo que
no haya pasado ya por `command_policy`: este módulo decide **cuáles** de los
comandos ya autorizados cuentan como verificación, nunca **qué** se ejecuta.

Sin E/S, sin subprocesos, sin reloj: se puede probar exhaustivamente contra
catálogos construidos a mano.
"""

from __future__ import annotations

from app.domain.entities.project_capabilities import ProjectCapabilities
from app.domain.entities.project_command import CommandName, ProjectCommandSet
from app.domain.services import command_run_rules

#: Orden canónico y determinista en el que se comprueban las verificaciones.
#: `compose_config` no aparece nunca: está bloqueado por decisión explícita
#: (ver `command_run_rules.BLOCKED_COMMANDS`) y no se ejecuta desde ningún sitio.
VERIFICATION_ORDER: tuple[CommandName, ...] = (
    CommandName.LINT,
    CommandName.TYPECHECK,
    CommandName.TEST,
    CommandName.BUILD,
)


def verification_commands(
    commands: ProjectCommandSet, capabilities: ProjectCapabilities
) -> tuple[CommandName, ...]:
    """Comandos de verificación que se ejecutan para este proyecto, en orden.

    Tres condiciones, las mismas que aplica el Command Runner a cada comando
    (ver `command_run_commands.RunCommand`), aplicadas aquí al conjunto entero:

    1. El proyecto lo declara en `allowed_commands`.
    2. No está bloqueado en esta versión (`compose_config`).
    3. Si exige una capacidad (`test` exige `run_tests`), el proyecto la declara.

    Un proyecto sin ningún comando de verificación declarado —como `erp`— no
    bloquea nunca la entrega por esta fase: no hay nada que comprobar.
    """
    resultado = []
    for nombre in VERIFICATION_ORDER:
        if not commands.has(nombre):
            continue
        if command_run_rules.is_blocked(nombre):
            continue
        capacidad = command_run_rules.required_capability(nombre)
        if capacidad is not None and not capabilities.has(capacidad):
            continue
        resultado.append(nombre)
    return tuple(resultado)
