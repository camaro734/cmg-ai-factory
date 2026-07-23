"""Lo que un agente de rol NO puede hacer: tocar ficheros o ejecutar comandos.

Restricción dura de diseño: un agente de rol (CTO, seguridad, revisor) solo lee
su contexto y devuelve datos. Su única ventana al mundo es un `LLMProvider`, que
tampoco puede tocar el disco. Estos tests no comprueban comportamiento:
comprueban **alcance**. Si alguien hace que un agente de rol importe subprocess,
un ejecutor de comandos, el ejecutor de agentes, git o herramientas de escritura
de ficheros, la suite se rompe aunque el código funcione — que es el objetivo,
igual que en `test_execution_no_side_effects.py`.

El cargador de yaml (`yaml_agent_catalog`) SÍ lee ficheros a propósito: es
infraestructura de configuración, no un agente de rol, y por eso no está en esta
lista.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Los módulos que forman un agente de rol: el puerto, sus reglas puras y las
#: tres implementaciones. Un módulo nuevo de agente de rol debe añadirse aquí a
#: mano, y eso se ve en el diff.
MODULOS_DE_AGENTE_DE_ROL = (
    "backend/app/domain/ports/role_agent.py",
    "backend/app/domain/ports/web_search.py",
    "backend/app/domain/services/role_agent_rules.py",
    "backend/app/domain/services/research_safety.py",
    "backend/app/application/role_agents/cto_agent.py",
    "backend/app/application/role_agents/security_agent.py",
    "backend/app/application/role_agents/reviewer_agent.py",
    "backend/app/application/role_agents/designer_agent.py",
    "backend/app/application/role_agents/researcher_agent.py",
)

#: Lo que un agente de rol no puede importar ni nombrar. Cada entrada es una
#: capacidad de efecto secundario que está fuera de su alcance por diseño.
PROHIBIDO = (
    "subprocess",
    "socket",
    "httpx",
    "requests",
    "urllib",
    "shutil",
    "command_executor",
    "agent_executor",
    "claude_code_executor",
    "sandboxed_command_executor",
    "workspace_git",
    "git_publisher",
    "git_provider",
    "open(",
    ".write_text(",
    ".write_bytes(",
)


@pytest.mark.parametrize("modulo", MODULOS_DE_AGENTE_DE_ROL)
def test_un_agente_de_rol_no_toca_ficheros_ni_ejecuta_comandos(modulo: str) -> None:
    contenido = (REPO_ROOT / modulo).read_text(encoding="utf-8").lower()

    culpables = [
        prohibido
        for prohibido in PROHIBIDO
        if f"import {prohibido}" in contenido
        or f"from {prohibido}" in contenido
        or (prohibido.startswith((".", "open(")) and prohibido in contenido)
    ]

    assert not culpables, (
        f"{modulo} usa capacidades fuera del alcance de un agente de rol: {culpables}. "
        "Un agente de rol solo lee su contexto y devuelve datos; no escribe "
        "ficheros ni ejecuta comandos."
    )


def test_todos_los_modulos_de_agente_de_rol_estan_en_la_lista() -> None:
    """Un módulo nuevo de agente de rol sin revisar aquí rompe la suite."""
    encontrados = {
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "backend" / "app" / "application" / "role_agents").glob("*.py")
        if p.name != "__init__.py"
    }
    esperados = {
        m for m in MODULOS_DE_AGENTE_DE_ROL if m.startswith("backend/app/application/role_agents/")
    }
    assert encontrados == esperados, (
        "La lista de módulos de agente de rol está desfasada. Añade el módulo "
        "nuevo a MODULOS_DE_AGENTE_DE_ROL y comprueba que respeta el alcance."
    )
