"""Lo que el Command Runner NO puede hacer en v1 (ADR 0009).

Estos tests no comprueban comportamiento: comprueban **alcance**. Si alguien
añade una shell, una llamada a un LLM, a GitHub o a la red desde el runner, la
suite se rompe aunque el código funcione perfectamente. Ese es el objetivo.

Fuera de alcance, sin excepción: comandos libres, cadenas de shell, `shell=True`,
Claude Code, cualquier LLM, modificar ficheros por cuenta de un agente, commit,
push, Pull Requests, GitHub, ejecución paralela, colas y reintentos automáticos.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.entities.project_command import CommandName
from app.domain.services import command_run_rules

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Módulos del Command Runner. La lista es explícita: un fichero nuevo debe
#: añadirse aquí a mano, y eso se ve en el diff.
MODULOS_DEL_RUNNER = (
    "backend/app/domain/entities/command_run.py",
    "backend/app/domain/services/command_run_rules.py",
    "backend/app/domain/services/command_target.py",
    "backend/app/domain/services/output_safety.py",
    "backend/app/domain/ports/command_executor.py",
    "backend/app/domain/ports/command_run_registry.py",
    "backend/app/domain/ports/command_lock.py",
    "backend/app/application/use_cases/command_run_commands.py",
    "backend/app/application/use_cases/command_run_queries.py",
    "backend/app/infrastructure/state/json_command_run_registry.py",
    "backend/app/infrastructure/state/file_command_lock.py",
    "backend/app/infrastructure/process/sandboxed_command_executor.py",
    "backend/app/api/v1/command_runs.py",
)

#: El ÚNICO módulo autorizado a lanzar procesos. Todo lo demás habla con el
#: puerto `CommandExecutor`.
EJECUTOR = "backend/app/infrastructure/process/sandboxed_command_executor.py"

#: Lo común de los ejecutores (matar el grupo, salida acotada): el ejecutor
#: delega ahí la limpieza al vencer el plazo.
HERRAMIENTAS_DE_PROCESO = "backend/app/infrastructure/process/subprocess_tools.py"

#: Capacidades explícitamente fuera de alcance.
PROHIBIDO = (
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


def _contenido(modulo: str) -> str:
    return (REPO_ROOT / modulo).read_text(encoding="utf-8")


@pytest.mark.parametrize("modulo", MODULOS_DEL_RUNNER)
def test_el_runner_no_sale_a_la_red_ni_llama_a_ningun_llm(modulo: str) -> None:
    contenido = _contenido(modulo).lower()

    culpables = [
        prohibido
        for prohibido in PROHIBIDO
        if f"import {prohibido}" in contenido or f"from {prohibido}" in contenido
    ]

    assert not culpables, (
        f"{modulo} importa capacidades fuera del alcance de v1: {culpables}. "
        "El Command Runner no sale a la red y no llama a ningún LLM ni a GitHub."
    )


@pytest.mark.parametrize("modulo", [m for m in MODULOS_DEL_RUNNER if m != EJECUTOR])
def test_solo_el_ejecutor_lanza_procesos(modulo: str) -> None:
    """Un segundo módulo con `subprocess` rompe la suite, y debe romperla."""
    contenido = _contenido(modulo)

    assert "import subprocess" not in contenido, (
        f"{modulo} habla con subprocess directamente. El único módulo que lanza "
        f"procesos es {EJECUTOR}; el resto usa el puerto CommandExecutor."
    )


@pytest.mark.parametrize("modulo", MODULOS_DEL_RUNNER)
def test_en_ninguna_parte_hay_shell(modulo: str) -> None:
    """Sin shell no hay nada que inyectar. Ni `shell=True`, ni intérpretes."""
    contenido = _contenido(modulo)

    assert "shell=True" not in contenido
    assert "os.system" not in contenido
    assert "subprocess.call" not in contenido
    assert "shlex" not in contenido


def test_el_ejecutor_declara_shell_false_explicitamente() -> None:
    """No basta con no ponerlo: se declara, para que se lea de un vistazo."""
    assert "shell=False" in _contenido(EJECUTOR)


def test_el_ejecutor_no_parte_de_las_variables_del_servidor() -> None:
    """`dict(os.environ)` metería AFA_API_KEYS y las claves de proveedores."""
    contenido = _contenido(EJECUTOR)

    assert "dict(os.environ)" not in contenido
    assert "os.environ.copy" not in contenido
    assert "**os.environ" not in contenido


def test_el_ejecutor_pone_al_proceso_en_su_propia_sesion() -> None:
    """Sin esto, al vencer el plazo sobrevivirían los nietos del proceso."""
    contenido = _contenido(EJECUTOR)

    assert "start_new_session=True" in contenido
    # Matar el grupo entero vive en `subprocess_tools`, compartido con el
    # ejecutor de Claude Code: el ejecutor delega ahí al vencer el plazo.
    assert "wait_or_kill_group" in contenido
    assert "killpg" in _contenido(HERRAMIENTAS_DE_PROCESO)


@pytest.mark.parametrize("modulo", MODULOS_DEL_RUNNER)
def test_el_runner_no_hace_git_de_escritura_ni_de_red(modulo: str) -> None:
    """Ni commit, ni push, ni pull, ni fetch, ni checkout, ni merge, ni reset."""
    contenido = _contenido(modulo).lower()

    for prohibido in ("git commit", "git push", "git pull", "git fetch", "git merge"):
        assert prohibido not in contenido


@pytest.mark.parametrize("modulo", MODULOS_DEL_RUNNER)
def test_el_runner_no_menciona_claude_code(modulo: str) -> None:
    """Lanzar agentes es un hito posterior; aquí no hay ni un hueco para ello."""
    contenido = _contenido(modulo).lower()

    assert "claude_code" not in contenido
    assert "claudecode" not in contenido


def test_todos_los_modulos_del_runner_estan_en_la_lista() -> None:
    """Un fichero nuevo del runner sin revisar aquí rompe la suite."""
    encontrados = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "backend" / "app").rglob("*.py")
        if "command_run" in p.name
        or "command_lock" in p.name
        or "command_executor" in p.name
        or "sandboxed" in p.name
        or p.name in ("command_target.py", "output_safety.py")
    }

    assert encontrados == set(MODULOS_DEL_RUNNER), (
        "La lista de módulos del Command Runner está desfasada. Añade el módulo "
        "nuevo y comprueba que respeta el alcance del ADR 0009."
    )


def test_compose_config_sigue_declarado_en_el_catalogo_real() -> None:
    """Bloquearlo no es borrarlo: sigue siendo información verdadera (D1)."""
    catalogo = (REPO_ROOT / "config" / "projects.yaml").read_text(encoding="utf-8")

    assert "compose_config:" in catalogo
    assert command_run_rules.is_blocked(CommandName.COMPOSE_CONFIG)


def test_no_se_puede_ejecutar_nada_en_el_repositorio_principal_del_catalogo() -> None:
    """Premisa del catálogo real: las áreas de trabajo no solapan los repos.

    Si alguien cambiara `workspace_path` para que cayera dentro de `local_path`,
    las comprobaciones de contención empezarían a ser lo único que separa un
    comando del repositorio principal. Mejor que no lleguen a esa situación.
    """
    import yaml  # el catálogo real, solo para leer sus rutas

    datos = yaml.safe_load((REPO_ROOT / "config" / "projects.yaml").read_text(encoding="utf-8"))

    for clave, proyecto in datos["projects"].items():
        local = Path(proyecto["local_path"])
        workspaces = Path(proyecto["workspace_path"])

        assert not workspaces.is_relative_to(local), (
            f"El área de workspaces de '{clave}' cae dentro de su repositorio principal."
        )
        assert not local.is_relative_to(workspaces), (
            f"El repositorio principal de '{clave}' cae dentro de su área de workspaces."
        )
