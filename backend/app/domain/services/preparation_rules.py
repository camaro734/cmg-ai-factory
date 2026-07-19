"""Reglas puras de qué preparación de dependencias corre antes de verificar.

La entrega no inventa comandos, igual que `verification_rules`: solo ejecuta
los que `config/projects.yaml` ya declara para el proyecto y que el Command
Runner no tiene bloqueados. Este módulo decide **cuáles** de las verificaciones
que van a correr necesitan que antes se preparen sus dependencias —'uv sync'
para lint/typecheck/test, 'npm ci' para build—, nunca **qué** se ejecuta: eso
sigue siendo el `argv` exacto que el catálogo declara para
`prepare_backend`/`prepare_frontend`.

Sin E/S, sin subprocesos, sin reloj: se puede probar exhaustivamente contra
catálogos construidos a mano, igual que su vecino.
"""

from __future__ import annotations

from app.domain.entities.project_capabilities import ProjectCapabilities
from app.domain.entities.project_command import CommandName, ProjectCommandSet
from app.domain.services import command_run_rules

#: Qué preparación exige cada verificación, si exige alguna. `compose_config`
#: no aparece: no es una verificación (ver `verification_rules.VERIFICATION_ORDER`).
PREPARATION_FOR: dict[CommandName, CommandName] = {
    CommandName.LINT: CommandName.PREPARE_BACKEND,
    CommandName.TYPECHECK: CommandName.PREPARE_BACKEND,
    CommandName.TEST: CommandName.PREPARE_BACKEND,
    CommandName.BUILD: CommandName.PREPARE_FRONTEND,
}


def preparation_commands(
    verifications: tuple[CommandName, ...],
    commands: ProjectCommandSet,
    capabilities: ProjectCapabilities,
) -> tuple[CommandName, ...]:
    """Preparaciones necesarias para las verificaciones dadas, en orden estable.

    `verifications` es el resultado ya filtrado de
    `verification_rules.verification_commands`: si una verificación no va a
    correr, su preparación tampoco hace falta. Cada preparación aparece como
    mucho una vez, aunque varias verificaciones la compartan (lint, typecheck y
    test comparten `prepare_backend`; no tiene sentido correr 'uv sync' tres
    veces). Las mismas tres condiciones que `verification_rules` aplica a cada
    verificación se aplican aquí a cada preparación:

    1. El proyecto la declara en `allowed_commands`.
    2. No está bloqueada en esta versión.
    3. Si exige una capacidad, el proyecto la declara.

    Un proyecto que no declare `prepare_backend` ni `prepare_frontend` no
    bloquea nunca esta fase: sigue verificando sin preparar nada, igual que
    hacía antes de que existiera esta fase.
    """
    vistas: set[CommandName] = set()
    resultado: list[CommandName] = []
    for verificacion in verifications:
        preparacion = PREPARATION_FOR.get(verificacion)
        if preparacion is None or preparacion in vistas:
            continue
        if not commands.has(preparacion):
            continue
        if command_run_rules.is_blocked(preparacion):
            continue
        capacidad = command_run_rules.required_capability(preparacion)
        if capacidad is not None and not capabilities.has(capacidad):
            continue
        vistas.add(preparacion)
        resultado.append(preparacion)
    return tuple(resultado)
