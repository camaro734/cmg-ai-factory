"""Reglas puras de qué verificaciones se ejecutan antes de una entrega.

Sin procesos, sin ficheros, sin red: solo la selección determinista de qué
comandos ya autorizados cuentan como verificación.
"""

from __future__ import annotations

from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import (
    CommandName,
    ProjectCommand,
    ProjectCommandSet,
)
from app.domain.services import verification_rules

TODAS_LAS_CAPACIDADES = ProjectCapabilities(
    frozenset({Capability.READ, Capability.CREATE_WORKSPACE, Capability.RUN_TESTS})
)


def _comando(nombre: CommandName) -> ProjectCommand:
    return ProjectCommand(name=nombre, argv=("true",), workdir=".")


def _comandos(*nombres: CommandName) -> ProjectCommandSet:
    return ProjectCommandSet(commands=tuple(_comando(n) for n in nombres))


# --- Qué se incluye ----------------------------------------------------------


def test_un_comando_declarado_y_sin_capacidad_exigida_se_incluye() -> None:
    comandos = _comandos(CommandName.LINT)

    assert verification_rules.verification_commands(comandos, ProjectCapabilities(frozenset())) == (
        CommandName.LINT,
    )


def test_el_orden_es_siempre_el_canonico() -> None:
    """Declarados en cualquier orden en el catálogo, se comprueban en el mismo."""
    comandos = ProjectCommandSet(
        commands=(
            _comando(CommandName.BUILD),
            _comando(CommandName.TEST),
            _comando(CommandName.LINT),
            _comando(CommandName.TYPECHECK),
        )
    )

    assert verification_rules.verification_commands(comandos, TODAS_LAS_CAPACIDADES) == (
        CommandName.LINT,
        CommandName.TYPECHECK,
        CommandName.TEST,
        CommandName.BUILD,
    )


# --- Qué se excluye -----------------------------------------------------------


def test_un_comando_no_declarado_no_se_incluye() -> None:
    comandos = _comandos(CommandName.LINT)

    resultado = verification_rules.verification_commands(comandos, TODAS_LAS_CAPACIDADES)

    assert CommandName.TEST not in resultado
    assert CommandName.BUILD not in resultado


def test_compose_config_nunca_se_incluye_aunque_este_declarado() -> None:
    """Bloqueado en el Command Runner (D1): la verificación no lo reintroduce."""
    comandos = _comandos(CommandName.COMPOSE_CONFIG, CommandName.LINT)

    resultado = verification_rules.verification_commands(comandos, TODAS_LAS_CAPACIDADES)

    assert CommandName.COMPOSE_CONFIG not in resultado
    assert resultado == (CommandName.LINT,)


def test_test_sin_la_capacidad_run_tests_no_se_incluye() -> None:
    comandos = _comandos(CommandName.TEST)
    sin_capacidad = ProjectCapabilities(frozenset({Capability.READ}))

    assert verification_rules.verification_commands(comandos, sin_capacidad) == ()


def test_un_proyecto_sin_comandos_declarados_no_tiene_verificaciones() -> None:
    assert (
        verification_rules.verification_commands(ProjectCommandSet(), TODAS_LAS_CAPACIDADES) == ()
    )
