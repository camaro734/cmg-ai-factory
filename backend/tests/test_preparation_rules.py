"""Reglas puras de qué preparación de dependencias corre antes de verificar.

Sin procesos, sin ficheros, sin red: solo la selección determinista de qué
preparaciones ya autorizadas hacen falta para las verificaciones dadas.
"""

from __future__ import annotations

import pytest

from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import (
    CommandName,
    ProjectCommand,
    ProjectCommandSet,
)
from app.domain.services import command_run_rules, preparation_rules

TODAS_LAS_CAPACIDADES = ProjectCapabilities(
    frozenset({Capability.READ, Capability.CREATE_WORKSPACE, Capability.RUN_TESTS})
)


def _comando(nombre: CommandName) -> ProjectCommand:
    return ProjectCommand(name=nombre, argv=("true",), workdir=".")


def _comandos(*nombres: CommandName) -> ProjectCommandSet:
    return ProjectCommandSet(commands=tuple(_comando(n) for n in nombres))


# --- Qué se incluye ----------------------------------------------------------


def test_lint_exige_preparar_el_backend() -> None:
    comandos = _comandos(CommandName.LINT, CommandName.PREPARE_BACKEND)

    assert preparation_rules.preparation_commands(
        (CommandName.LINT,), comandos, TODAS_LAS_CAPACIDADES
    ) == (CommandName.PREPARE_BACKEND,)


def test_build_exige_preparar_el_frontend() -> None:
    comandos = _comandos(CommandName.BUILD, CommandName.PREPARE_FRONTEND)

    assert preparation_rules.preparation_commands(
        (CommandName.BUILD,), comandos, TODAS_LAS_CAPACIDADES
    ) == (CommandName.PREPARE_FRONTEND,)


def test_lint_typecheck_y_test_comparten_una_sola_preparacion() -> None:
    """'uv sync' no se repite tres veces aunque tres verificaciones lo exijan."""
    comandos = _comandos(
        CommandName.LINT, CommandName.TYPECHECK, CommandName.TEST, CommandName.PREPARE_BACKEND
    )

    resultado = preparation_rules.preparation_commands(
        (CommandName.LINT, CommandName.TYPECHECK, CommandName.TEST),
        comandos,
        TODAS_LAS_CAPACIDADES,
    )

    assert resultado == (CommandName.PREPARE_BACKEND,)


def test_backend_y_frontend_se_preparan_los_dos_en_orden_estable() -> None:
    comandos = _comandos(
        CommandName.LINT,
        CommandName.BUILD,
        CommandName.PREPARE_BACKEND,
        CommandName.PREPARE_FRONTEND,
    )

    resultado = preparation_rules.preparation_commands(
        (CommandName.LINT, CommandName.BUILD), comandos, TODAS_LAS_CAPACIDADES
    )

    assert resultado == (CommandName.PREPARE_BACKEND, CommandName.PREPARE_FRONTEND)


# --- Qué se excluye -----------------------------------------------------------


def test_una_verificacion_sin_preparacion_asociada_no_exige_nada() -> None:
    """`compose_config` no aparece en `PREPARATION_FOR`: no exige nada."""
    comandos = _comandos(CommandName.COMPOSE_CONFIG)

    assert (
        preparation_rules.preparation_commands(
            (CommandName.COMPOSE_CONFIG,), comandos, TODAS_LAS_CAPACIDADES
        )
        == ()
    )


def test_una_verificacion_que_no_va_a_correr_no_arrastra_su_preparacion() -> None:
    """Si la verificación no está en la lista ya filtrada, su preparación tampoco."""
    comandos = _comandos(CommandName.PREPARE_BACKEND)

    assert preparation_rules.preparation_commands((), comandos, TODAS_LAS_CAPACIDADES) == ()


def test_un_proyecto_que_no_declara_la_preparacion_no_bloquea_nada() -> None:
    """Un proyecto sin 'prepare_backend'/'prepare_frontend' sigue verificando sin preparar."""
    comandos = _comandos(CommandName.LINT)

    assert (
        preparation_rules.preparation_commands((CommandName.LINT,), comandos, TODAS_LAS_CAPACIDADES)
        == ()
    )


def test_una_preparacion_sin_la_capacidad_exigida_no_se_incluye(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ninguna preparación exige capacidad hoy; esta prueba fija que, si algún día
    lo hiciera, `preparation_rules` la respetaría igual que `verification_rules`."""
    monkeypatch.setattr(
        command_run_rules,
        "REQUIRED_CAPABILITY",
        {CommandName.PREPARE_BACKEND: Capability.RUN_TESTS},
    )
    comandos = _comandos(CommandName.LINT, CommandName.PREPARE_BACKEND)
    sin_capacidad = ProjectCapabilities(frozenset({Capability.READ}))

    assert (
        preparation_rules.preparation_commands((CommandName.LINT,), comandos, sin_capacidad) == ()
    )


def test_un_proyecto_sin_comandos_declarados_no_tiene_preparaciones() -> None:
    assert (
        preparation_rules.preparation_commands(
            (CommandName.LINT,), ProjectCommandSet(), TODAS_LAS_CAPACIDADES
        )
        == ()
    )
