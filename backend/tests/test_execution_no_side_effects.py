"""Lo que el Execution Engine NO puede hacer en v1 (ADR 0008).

Estos tests no comprueban comportamiento: comprueban **alcance**. Si alguien
añade una llamada a un LLM, a GitHub, a la red o a un subproceso desde el motor,
la suite se rompe aunque el código funcione perfectamente. Ese es el objetivo.

Fuera de alcance, sin excepción: ejecutar Claude Code, llamar a cualquier LLM,
ejecutar comandos del catálogo o pruebas, modificar ficheros del proyecto, hacer
commit, push o Pull Requests, hablar con GitHub y tocar producción.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.application.use_cases.execution_commands import (
    CancelExecution,
    CreateExecution,
    PrepareExecution,
)
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.execution import ExecutionStatus
from tests.test_execution_engine import TAREA_LOW, crear

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Módulos del motor. La lista es explícita: un fichero nuevo del Execution
#: Engine debe añadirse aquí a mano, y eso se ve en el diff.
MODULOS_DEL_MOTOR = (
    "backend/app/domain/entities/execution.py",
    "backend/app/domain/services/execution_rules.py",
    "backend/app/domain/ports/execution_registry.py",
    "backend/app/application/use_cases/execution_commands.py",
    "backend/app/application/use_cases/execution_queries.py",
    "backend/app/infrastructure/state/json_execution_registry.py",
    # Adaptador Postgres del registro (ADR 0012): mismo puerto que el JSON, sin
    # red ni subprocesos ni LLM. Solo persiste; no amplía el alcance del motor.
    "backend/app/infrastructure/state/postgres_execution_registry.py",
    "backend/app/api/v1/executions.py",
)

#: Lo que el motor no puede importar ni nombrar. Cada entrada es una capacidad
#: que está explícitamente fuera de alcance en v1.
PROHIBIDO = (
    "subprocess",
    "httpx",
    "requests",
    "urllib",
    "socket",
    "anthropic",
    "openai",
    "github",
    "llm_provider",
    "git_provider",
)


@pytest.mark.parametrize("modulo", MODULOS_DEL_MOTOR)
def test_el_motor_no_importa_red_ni_subprocesos_ni_llm(modulo: str) -> None:
    contenido = (REPO_ROOT / modulo).read_text(encoding="utf-8").lower()

    culpables = [
        prohibido
        for prohibido in PROHIBIDO
        if f"import {prohibido}" in contenido or f"from {prohibido}" in contenido
    ]

    assert not culpables, (
        f"{modulo} importa capacidades fuera del alcance de v1: {culpables}. "
        "El Execution Engine no ejecuta procesos, no sale a la red y no llama a "
        "ningún LLM ni a GitHub (ADR 0008)."
    )


def test_todos_los_modulos_del_motor_estan_en_la_lista() -> None:
    """Un fichero nuevo del motor sin revisar aquí rompe la suite."""
    encontrados = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "backend" / "app").rglob("*execution*.py")
    }
    # El plan y sus schemas son del Orchestrator, no del motor.
    encontrados -= {"backend/app/domain/entities/execution_plan.py"}

    assert encontrados == set(MODULOS_DEL_MOTOR), (
        "La lista de módulos del Execution Engine está desfasada. Añade el "
        "módulo nuevo y comprueba que respeta el alcance del ADR 0008."
    )


def test_el_motor_no_ejecuta_comandos_del_catalogo() -> None:
    """El catálogo declara comandos; en este hito nada los ejecuta (ADR 0006)."""
    for modulo in MODULOS_DEL_MOTOR:
        contenido = (REPO_ROOT / modulo).read_text(encoding="utf-8")
        assert "allowed_commands" not in contenido
        assert "run_tests" not in contenido


def test_crear_y_cancelar_no_ejecutan_ningun_proceso(
    crear_ejecucion: CreateExecution,
    cancelar_ejecucion: CancelExecution,
    planificador: PlanWorkRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ni un solo subproceso hasta que se pide 'prepare' explícitamente.

    Se sabotea `subprocess.run` entero: si algo intentara lanzar git —o
    cualquier otra cosa— el test falla en vez de pasar por casualidad.
    """

    def prohibido(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"El motor ha intentado ejecutar un proceso: {args!r}")

    monkeypatch.setattr(subprocess, "run", prohibido)

    ejecucion = crear(crear_ejecucion, planificador)
    cancelada = cancelar_ejecucion.execute(
        ejecucion.record.execution_id.value, cancelled_by="test-admin"
    )

    assert cancelada.record.status is ExecutionStatus.CANCELLED


def test_preparar_no_modifica_ni_un_fichero_del_repositorio_principal(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    repositorio_temporal: Path,
) -> None:
    """Preparar crea un worktree aparte; el repositorio principal no se toca.

    Ni contenido, ni rama, ni limpieza: exactamente igual antes y después.
    """
    antes = _estado_del_repositorio(repositorio_temporal)

    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_LOW)
    preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")

    assert _estado_del_repositorio(repositorio_temporal) == antes


def test_el_workspace_preparado_esta_vacio_de_trabajo(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    workspace_registry: object,
) -> None:
    """Preparar deja una zona de trabajo limpia: no se ha escrito ni un cambio."""
    ejecucion = crear(crear_ejecucion, planificador)
    preparada = preparar_ejecucion.execute(
        ejecucion.record.execution_id.value, prepared_by="test-admin"
    )

    workspace_id = preparada.record.workspace_id
    assert workspace_id is not None
    record = workspace_registry.get(workspace_id)  # type: ignore[attr-defined]
    assert record is not None

    estado = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=record.path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert estado.stdout == ""


def _estado_del_repositorio(repo: Path) -> tuple[object, ...]:
    ficheros = {
        (p.relative_to(repo).as_posix(), p.read_bytes())
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    rama = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    estado = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return (frozenset(ficheros), rama, estado)
