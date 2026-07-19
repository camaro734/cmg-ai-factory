"""Reglas puras del Command Runner (ADR 0009).

Sin procesos, sin ficheros, sin red: identificadores, plazos, comandos
bloqueados, capacidades exigidas y transiciones.
"""

from __future__ import annotations

import pytest

from app.domain.entities.command_run import CommandRunStatus
from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_command import CommandName
from app.domain.services import command_run_rules

# --- Identificador ----------------------------------------------------------


def test_el_identificador_es_determinista() -> None:
    primero = command_run_rules.build_command_run_id("peticion-1", CommandName.TEST)
    segundo = command_run_rules.build_command_run_id("peticion-1", CommandName.TEST)

    assert primero == segundo


def test_dos_peticiones_distintas_dan_identificadores_distintos() -> None:
    """La unicidad del identificador es la defensa contra duplicados."""
    primero = command_run_rules.build_command_run_id("peticion-1", CommandName.TEST)
    segundo = command_run_rules.build_command_run_id("peticion-2", CommandName.TEST)

    assert primero != segundo


def test_el_identificador_lleva_el_nombre_del_comando() -> None:
    run_id = command_run_rules.build_command_run_id("peticion-1", CommandName.TYPECHECK)

    assert run_id.value.startswith("run--typecheck--")


def test_el_identificador_no_admite_barras_ni_puntos() -> None:
    """Llega por URL y da nombre a un fichero: no debe expresar travesía."""
    run_id = command_run_rules.build_command_run_id("../../etc/passwd", CommandName.LINT)

    assert "/" not in run_id.value
    assert "." not in run_id.value


def test_el_identificador_del_comando_compuesto_usa_guiones() -> None:
    run_id = command_run_rules.build_command_run_id("p", CommandName.COMPOSE_CONFIG)

    assert run_id.value.startswith("run--compose-config--")


# --- Plazos -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("comando", "esperado"),
    [
        (CommandName.LINT, 120),
        (CommandName.TYPECHECK, 120),
        (CommandName.TEST, 300),
        (CommandName.BUILD, 300),
        (CommandName.PREPARE_BACKEND, 300),
        (CommandName.PREPARE_FRONTEND, 300),
    ],
)
def test_los_plazos_son_los_aprobados(comando: CommandName, esperado: int) -> None:
    assert command_run_rules.timeout_for(comando) == esperado


def test_todos_los_comandos_tienen_plazo() -> None:
    """Un comando sin plazo se ejecutaría sin límite. No puede haber huecos."""
    assert set(command_run_rules.TIMEOUTS) == set(CommandName)


# --- Comandos bloqueados ----------------------------------------------------


def test_compose_config_esta_bloqueado() -> None:
    """Habla con el socket de Docker: privilegios elevados de facto (ADR 0009)."""
    assert command_run_rules.is_blocked(CommandName.COMPOSE_CONFIG)


@pytest.mark.parametrize(
    "comando",
    [
        CommandName.TEST,
        CommandName.LINT,
        CommandName.TYPECHECK,
        CommandName.BUILD,
        CommandName.PREPARE_BACKEND,
        CommandName.PREPARE_FRONTEND,
    ],
)
def test_los_demas_comandos_no_estan_bloqueados(comando: CommandName) -> None:
    assert not command_run_rules.is_blocked(comando)


# --- Red ----------------------------------------------------------------------


@pytest.mark.parametrize("comando", [CommandName.PREPARE_BACKEND, CommandName.PREPARE_FRONTEND])
def test_las_preparaciones_exigen_red(comando: CommandName) -> None:
    """Son la única excepción a "sin red": necesitan alcanzar el registro de paquetes."""
    assert command_run_rules.requires_network(comando)


@pytest.mark.parametrize(
    "comando",
    [CommandName.TEST, CommandName.LINT, CommandName.TYPECHECK, CommandName.BUILD],
)
def test_las_verificaciones_no_exigen_red(comando: CommandName) -> None:
    assert not command_run_rules.requires_network(comando)


# --- Capacidades ------------------------------------------------------------


def test_test_exige_la_capacidad_run_tests() -> None:
    assert command_run_rules.required_capability(CommandName.TEST) is Capability.RUN_TESTS


@pytest.mark.parametrize(
    "comando",
    [
        CommandName.LINT,
        CommandName.TYPECHECK,
        CommandName.BUILD,
        CommandName.PREPARE_BACKEND,
        CommandName.PREPARE_FRONTEND,
    ],
)
def test_el_resto_se_autoriza_solo_con_el_catalogo(comando: CommandName) -> None:
    """Estar declarado en `allowed_commands` ya es la autorización (D5)."""
    assert command_run_rules.required_capability(comando) is None


# --- Estado final -----------------------------------------------------------


def test_codigo_cero_es_exito() -> None:
    assert command_run_rules.status_for(0, timed_out=False) is CommandRunStatus.SUCCEEDED


@pytest.mark.parametrize("codigo", [1, 2, 127, None])
def test_cualquier_otro_desenlace_es_fallo(codigo: int | None) -> None:
    assert command_run_rules.status_for(codigo, timed_out=False) is CommandRunStatus.FAILED


def test_el_plazo_vencido_manda_sobre_el_codigo() -> None:
    """Un proceso matado por plazo no aporta código propio: es 'timed_out'."""
    assert command_run_rules.status_for(None, timed_out=True) is CommandRunStatus.TIMED_OUT
    assert command_run_rules.status_for(0, timed_out=True) is CommandRunStatus.TIMED_OUT


# --- Transiciones -----------------------------------------------------------


def test_en_v1_no_existen_pending_ni_cancelled() -> None:
    """Solo estados alcanzables (D4): sin cola no hay espera ni cancelación."""
    assert {estado.value for estado in CommandRunStatus} == {
        "running",
        "succeeded",
        "failed",
        "timed_out",
    }


@pytest.mark.parametrize("origen", list(CommandRunStatus))
@pytest.mark.parametrize("destino", list(CommandRunStatus))
def test_solo_se_sale_de_running(origen: CommandRunStatus, destino: CommandRunStatus) -> None:
    """Las 16 combinaciones: solo las tres salidas de 'running' pasan."""
    permitida = origen is CommandRunStatus.RUNNING and destino is not CommandRunStatus.RUNNING

    assert command_run_rules.can_transition(origen, destino) is permitida


@pytest.mark.parametrize(
    "estado",
    [CommandRunStatus.SUCCEEDED, CommandRunStatus.FAILED, CommandRunStatus.TIMED_OUT],
)
def test_los_estados_finales_son_terminales(estado: CommandRunStatus) -> None:
    """Sin reintentos automáticos: relanzar exige un run_request_id nuevo."""
    assert command_run_rules.ALLOWED_TRANSITIONS[estado] == frozenset()
