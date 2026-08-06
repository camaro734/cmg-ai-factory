"""Alcance del Claude Code Adapter, fijado por tests estructurales.

Estos tests **no comprueban comportamiento**: comprueban que el código no puede
hacer cosas que están fuera de alcance. Es deliberado que fallen aunque el
adaptador funcione perfectamente.

Fuera de alcance en v1, sin excepción: commits, push, Pull Requests, GitHub API,
`Bash` dentro de Claude, ejecutar pruebas desde Claude, varios agentes en
paralelo, otros proveedores de LLM, producción y ejecución fuera del workspace
(ADR 0010).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Módulos del Claude Code Adapter. La lista es explícita: un fichero nuevo debe
#: añadirse aquí a mano, y eso se ve en el diff.
MODULOS_DEL_ADAPTADOR = (
    "backend/app/domain/entities/agent_run.py",
    "backend/app/domain/services/agent_run_rules.py",
    "backend/app/domain/services/agent_prompt.py",
    "backend/app/domain/services/agent_target.py",
    "backend/app/domain/ports/agent_executor.py",
    "backend/app/domain/ports/agent_run_registry.py",
    "backend/app/domain/ports/workspace_change_inspector.py",
    "backend/app/application/use_cases/agent_run_commands.py",
    "backend/app/application/use_cases/agent_run_queries.py",
    "backend/app/infrastructure/state/json_agent_run_registry.py",
    # Adaptador Postgres del registro (ADR 0012): mismo puerto que el JSON. Solo
    # persiste; no sale a la red, no lanza procesos ni amplía el alcance del agente.
    "backend/app/infrastructure/state/postgres_agent_run_registry.py",
    "backend/app/infrastructure/process/claude_code_executor.py",
    "backend/app/infrastructure/git/local_workspace_change_inspector.py",
    "backend/app/api/v1/agent_runs.py",
)

#: Los DOS únicos módulos autorizados a lanzar procesos, cada uno con su motivo.
#: Que sean dos y no uno es una decisión revisable en el diff: el ejecutor lanza
#: el agente, y el inspector mide los cambios con git.
EJECUTOR = "backend/app/infrastructure/process/claude_code_executor.py"
INSPECTOR = "backend/app/infrastructure/git/local_workspace_change_inspector.py"
LANZAN_PROCESOS = (EJECUTOR, INSPECTOR)

#: Lo común de los ejecutores (matar el grupo, salida acotada): el ejecutor
#: delega ahí la limpieza al vencer el plazo.
HERRAMIENTAS_DE_PROCESO = "backend/app/infrastructure/process/subprocess_tools.py"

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

#: Flags de Claude Code que ampliarían el alcance del agente más allá de lo
#: aprobado. Ninguno debe aparecer en ningún módulo.
FLAGS_PROHIBIDOS = (
    "--add-dir",
    "--dangerously-skip-permissions",
    "--allow-dangerously-skip-permissions",
    "bypassPermissions",
    "--mcp-config",
    "--plugin-dir",
)

#: Nombres de variables de credencial. Solo pueden aparecer en el ejecutor, y
#: allí únicamente dentro del comentario que documenta que NO se pasan.
VARIABLES_DE_CREDENCIAL = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GITHUB_TOKEN",
    "AFA_API_KEYS",
    "SSH_AUTH_SOCK",
)


def _contenido(modulo: str) -> str:
    return (REPO_ROOT / modulo).read_text(encoding="utf-8")


def _codigo(modulo: str) -> str:
    """El módulo **sin comentarios ni docstrings**: solo lo que se ejecuta.

    Una búsqueda de texto plano sobre el fichero entero no distingue entre hacer
    algo y explicar por qué no se hace. Estos módulos documentan a conciencia sus
    prohibiciones —"no se pasa `ANTHROPIC_API_KEY`", "nunca `--add-dir`"—, y esa
    prosa es justo lo que hay que poder escribir sin que la suite lo confunda con
    una infracción. Es el mismo problema que `scripts/preflight.sh` documenta al
    excluirse a sí mismo, resuelto aquí sin puntos ciegos: en lugar de exceptuar
    ficheros, se mira solo el código.

    `ast.unparse` no emite comentarios, y los docstrings se retiran del árbol
    antes. Las cadenas de verdad —las que acaban en el `argv`— se conservan, que
    es exactamente lo que se quiere inspeccionar.
    """
    arbol = ast.parse(_contenido(modulo))

    for nodo in ast.walk(arbol):
        if not isinstance(nodo, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        cuerpo = nodo.body
        if (
            cuerpo
            and isinstance(cuerpo[0], ast.Expr)
            and isinstance(cuerpo[0].value, ast.Constant)
            and isinstance(cuerpo[0].value.value, str)
        ):
            cuerpo.pop(0)
            if not cuerpo:
                # Un cuerpo vacío no se puede reconstruir.
                cuerpo.append(ast.Pass())

    return ast.unparse(arbol)


@pytest.mark.parametrize("modulo", MODULOS_DEL_ADAPTADOR)
def test_el_adaptador_no_sale_a_la_red_ni_usa_sdks(modulo: str) -> None:
    """El agente habla con la API de Anthropic; la plataforma no.

    Quien llama a Anthropic es el binario de Claude Code, en su propio proceso.
    Ningún módulo nuestro debe importar un cliente HTTP ni un SDK de proveedor:
    si lo hiciera, estaríamos construyendo un segundo camino a la red que nadie
    ha revisado.
    """
    codigo = _codigo(modulo)
    for prohibido in PROHIBIDO:
        assert f"import {prohibido}" not in codigo, (
            f"{modulo} importa '{prohibido}', fuera del alcance del adaptador."
        )


@pytest.mark.parametrize("modulo", [m for m in MODULOS_DEL_ADAPTADOR if m not in LANZAN_PROCESOS])
def test_solo_dos_modulos_lanzan_procesos(modulo: str) -> None:
    """Lanzar procesos está concentrado en dos ficheros, y solo dos."""
    assert "import subprocess" not in _codigo(modulo)


@pytest.mark.parametrize("modulo", MODULOS_DEL_ADAPTADOR)
def test_en_ninguna_parte_hay_shell(modulo: str) -> None:
    """Sin shell no hay nada que inyectar."""
    codigo = _codigo(modulo)
    assert "shell=True" not in codigo
    assert "os.system" not in codigo
    assert "subprocess.call" not in codigo
    assert "shlex" not in codigo


@pytest.mark.parametrize("modulo", LANZAN_PROCESOS)
def test_los_que_lanzan_procesos_declaran_shell_false(modulo: str) -> None:
    assert "shell=False" in _codigo(modulo)


def test_el_ejecutor_no_parte_de_las_variables_del_servidor() -> None:
    codigo = _codigo(EJECUTOR)
    assert "dict(os.environ)" not in codigo
    assert "os.environ.copy" not in codigo
    assert "**os.environ" not in codigo


def test_el_ejecutor_pone_al_agente_en_su_propia_sesion() -> None:
    """Sin esto, vencido el plazo sobrevivirían los procesos hijos de Claude."""
    codigo = _codigo(EJECUTOR)
    assert "start_new_session=True" in codigo
    # Matar el grupo entero vive en `subprocess_tools`, compartido con el
    # Command Runner: el ejecutor delega ahí al vencer el plazo.
    assert "wait_or_kill_group" in codigo
    assert "killpg" in _codigo(HERRAMIENTAS_DE_PROCESO)


@pytest.mark.parametrize("modulo", MODULOS_DEL_ADAPTADOR)
def test_el_adaptador_no_hace_git_de_escritura_ni_de_red(modulo: str) -> None:
    """Ni commit, ni push, ni add: el workspace queda sucio y lo revisa alguien."""
    codigo = _codigo(modulo).lower()
    for prohibido in (
        "git commit",
        "git push",
        "git pull",
        "git fetch",
        "git merge",
        "git add",
    ):
        assert prohibido not in codigo, f"{modulo} menciona '{prohibido}'."


@pytest.mark.parametrize("modulo", MODULOS_DEL_ADAPTADOR)
def test_no_aparecen_flags_que_amplien_el_alcance(modulo: str) -> None:
    """`--add-dir` sacaría al agente del workspace; el resto le daría permisos."""
    codigo = _codigo(modulo)
    for flag in FLAGS_PROHIBIDOS:
        assert flag not in codigo, f"{modulo} menciona el flag prohibido '{flag}'."


@pytest.mark.parametrize("modulo", MODULOS_DEL_ADAPTADOR)
def test_ningun_modulo_pasa_variables_de_credencial(modulo: str) -> None:
    """Documentar que no se pasan está bien; nombrarlas en el código, no.

    Se mira el código sin prosa, así que el ejecutor puede explicar en su
    docstring exactamente cuáles deja fuera —que es información valiosa— sin que
    eso cuente como declararlas.
    """
    codigo = _codigo(modulo)
    for variable in VARIABLES_DE_CREDENCIAL:
        assert variable not in codigo, f"{modulo} nombra '{variable}' en código ejecutable."


def test_el_adaptador_no_copia_la_sesion_del_usuario() -> None:
    """La preparación es manual (ADR 0010): nada de copiar desde ~/.claude."""
    for modulo in MODULOS_DEL_ADAPTADOR:
        codigo = _codigo(modulo)
        assert "shutil.copy" not in codigo
        assert "expanduser" not in codigo
        assert "Path.home()" not in codigo


def test_el_prompt_no_incrusta_rutas() -> None:
    """El agente ya se ejecuta dentro del workspace: no hace falta nombrarlo."""
    codigo = _codigo("backend/app/domain/services/agent_prompt.py")
    assert "workspace_path" not in codigo
    assert "local_path" not in codigo
    assert "/opt/" not in codigo


def test_bash_esta_prohibido_y_no_esta_permitido() -> None:
    """La prohibición se declara por los dos lados, y son listas distintas."""
    from app.domain.services.agent_target import ALLOWED_TOOLS, DISALLOWED_TOOLS

    assert "Bash" not in ALLOWED_TOOLS
    assert "Bash" in DISALLOWED_TOOLS
    assert "WebFetch" in DISALLOWED_TOOLS
    assert "WebSearch" in DISALLOWED_TOOLS
    # Y ninguna herramienta puede estar en las dos listas a la vez.
    assert not set(ALLOWED_TOOLS) & set(DISALLOWED_TOOLS)


def test_el_modo_de_permisos_no_salta_las_comprobaciones() -> None:
    from app.domain.services.agent_target import PERMISSION_MODE

    assert PERMISSION_MODE == "acceptEdits"


def test_todos_los_modulos_del_adaptador_estan_en_la_lista() -> None:
    """Un fichero nuevo del adaptador sin revisar aquí rompe la suite."""
    encontrados = {
        ruta.relative_to(REPO_ROOT).as_posix()
        for ruta in (REPO_ROOT / "backend" / "app").rglob("*.py")
        if "agent_run" in ruta.name
        or "agent_prompt" in ruta.name
        or "agent_target" in ruta.name
        or "agent_executor" in ruta.name
        or "claude" in ruta.name
        or "workspace_change_inspector" in ruta.name
    }

    assert encontrados == set(MODULOS_DEL_ADAPTADOR), (
        "La lista de módulos del adaptador no coincide con los ficheros del "
        f"proyecto. Sobran o faltan: {encontrados ^ set(MODULOS_DEL_ADAPTADOR)}"
    )


def test_el_runner_de_comandos_sigue_sin_mencionar_claude() -> None:
    """El slice nuevo es independiente: no se ha colado en el Command Runner.

    El ADR 0009 dejó fijado que ningún módulo del runner menciona Claude Code.
    Ese test sigue existiendo; este comprueba desde el otro lado que la
    separación se ha mantenido en lugar de ampliar el runner.
    """
    from tests.test_command_runner_scope import MODULOS_DEL_RUNNER

    solapamiento = set(MODULOS_DEL_RUNNER) & set(MODULOS_DEL_ADAPTADOR)
    assert not solapamiento, (
        f"Estos módulos están en los dos slices: {sorted(solapamiento)}. "
        "El adaptador debe reutilizar los del runner importándolos, no "
        "declarándolos como suyos."
    )


def test_el_inspector_de_cambios_es_de_solo_lectura() -> None:
    """Su lista blanca tiene dos formas, ambas de lectura."""
    from app.infrastructure.git.local_workspace_change_inspector import (
        ALLOWED_COMMANDS,
        FORBIDDEN_SUBCOMMANDS,
    )

    assert frozenset({("status",), ("diff",)}) == ALLOWED_COMMANDS
    for escritura in ("add", "commit", "push", "checkout", "reset", "clean"):
        assert escritura in FORBIDDEN_SUBCOMMANDS


def test_la_lista_blanca_del_workspace_git_no_ha_crecido() -> None:
    """No se ha colado `diff` en el adaptador que escribe.

    Medir cambios necesita `git diff`. Se resolvió con un inspector aparte, no
    ampliando la lista del `LocalWorkspaceGit`, que además crea ramas y
    worktrees. Si alguien lo ampliara, este test lo dice.
    """
    from app.infrastructure.git.local_workspace_git import ALLOWED_COMMANDS

    assert {forma[0] for forma in ALLOWED_COMMANDS} == {
        "worktree",
        "rev-parse",
        "status",
        "branch",
    }
