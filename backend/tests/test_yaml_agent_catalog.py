"""Pruebas del catálogo declarativo de agentes.

Se comprueba que el catálogo real que se envía en `agents/` es válido y que sus
tres agentes LLM se construyen con el resolver (real o stub), y que un yaml
inválido o un prompt.md ausente fallan ruidosamente al cargar, nunca en silencio.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.exceptions import ConfigurationError, NotImplementedAdapterError
from app.domain.entities.agent import AgentRole
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.role_agent import RoleAgentContext
from app.infrastructure.config_files.yaml_agent_catalog import (
    AgentExecution,
    YamlAgentCatalog,
)
from app.infrastructure.llm.resolver import build_provider_resolver
from app.infrastructure.llm.role_agent_factory import RoleAgents, build_role_agents
from tests.test_provider_resolver import _FakeRegistry, _FakeVault, _settings

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / "agents"

VALID_YAML = """\
name: {name}
role: {role}
description: un agente de prueba
execution: {execution}
provider: anthropic
model: claude-x
"""


def _stub_resolver() -> object:
    return build_provider_resolver(_settings(), registry=_FakeRegistry(), vault=_FakeVault())


def _write_agent(
    agents_dir: Path,
    dirname: str,
    *,
    body: str | None = None,
    prompt: str | None = "un prompt de sistema",
    **fields: str,
) -> None:
    carpeta = agents_dir / dirname
    carpeta.mkdir(parents=True)
    if body is None:
        defaults = {"name": dirname, "role": dirname, "execution": "llm_provider"}
        defaults.update(fields)
        body = VALID_YAML.format(**defaults)
    (carpeta / "agent.yaml").write_text(body, encoding="utf-8")
    if prompt is not None:
        (carpeta / "prompt.md").write_text(prompt, encoding="utf-8")


# --- El catálogo real que se envía ------------------------------------------


def test_el_catalogo_real_es_valido() -> None:
    catalogo = YamlAgentCatalog(AGENTS_DIR)
    roles = {d.agent.role for d in catalogo.definitions()}
    assert roles == set(AgentRole)  # los cinco roles declarados


def test_los_agentes_llm_traen_prompt_y_los_de_claude_code_no() -> None:
    catalogo = YamlAgentCatalog(AGENTS_DIR)

    cto = catalogo.get(AgentRole.CTO)
    assert cto is not None
    assert cto.execution is AgentExecution.LLM_PROVIDER
    assert cto.prompt is not None and cto.prompt.strip()

    developer = catalogo.get(AgentRole.DEVELOPER)
    assert developer is not None
    assert developer.execution is AgentExecution.CLAUDE_CODE_ADAPTER
    assert developer.prompt is None  # su prompt lo compone el servidor, no un fichero


def test_construye_los_tres_agentes_con_el_resolver_stub() -> None:
    catalogo = YamlAgentCatalog(AGENTS_DIR)
    agentes = build_role_agents(catalogo, _stub_resolver())  # type: ignore[arg-type]

    assert isinstance(agentes, RoleAgents)
    assert agentes.cto.role is AgentRole.CTO
    assert agentes.security.role is AgentRole.SECURITY
    assert agentes.reviewer.role is AgentRole.REVIEWER
    assert agentes.designer.role is AgentRole.DESIGNER


async def test_con_el_resolver_stub_los_agentes_fallan_ruidosamente_al_usarse() -> None:
    # "Funciona con el stub" = se construye; al invocarlo sin credencial, el
    # proxy perezoso resuelve al stub, que lanza en vez de fingir una respuesta.
    catalogo = YamlAgentCatalog(AGENTS_DIR)
    agentes = build_role_agents(catalogo, _stub_resolver())  # type: ignore[arg-type]

    contexto = RoleAgentContext(
        request=WorkRequest(id="wr", description="x"), project=ProjectKey.FACTORY
    )
    with pytest.raises(NotImplementedAdapterError):
        await agentes.cto.run(contexto)


# --- Yaml inválido: falla al cargar -----------------------------------------


def test_un_directorio_vacio_falla(tmp_path: Path) -> None:
    (tmp_path / "agents").mkdir()
    with pytest.raises(ConfigurationError):
        YamlAgentCatalog(tmp_path / "agents")


def test_un_directorio_inexistente_falla(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        YamlAgentCatalog(tmp_path / "no-existe")


def test_un_rol_desconocido_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(agents, "raro", role="arquitecto")
    with pytest.raises(ConfigurationError, match="rol desconocido"):
        YamlAgentCatalog(agents)


def test_un_proveedor_desconocido_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(
        agents,
        "cto",
        body=VALID_YAML.format(name="cto", role="cto", execution="llm_provider").replace(
            "provider: anthropic", "provider: mistral"
        ),
    )
    with pytest.raises(ConfigurationError, match="proveedor desconocido"):
        YamlAgentCatalog(agents)


def test_un_modo_de_ejecucion_desconocido_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(agents, "cto", role="cto", execution="telepatia")
    with pytest.raises(ConfigurationError, match="ejecución desconocido"):
        YamlAgentCatalog(agents)


def test_un_campo_desconocido_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    body = VALID_YAML.format(name="cto", role="cto", execution="llm_provider") + "color: azul\n"
    _write_agent(agents, "cto", body=body)
    with pytest.raises(ConfigurationError, match="campos desconocidos"):
        YamlAgentCatalog(agents)


def test_un_yaml_que_no_es_un_mapa_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(agents, "cto", body="- esto\n- es una lista\n")
    with pytest.raises(ConfigurationError, match="mapa de campos"):
        YamlAgentCatalog(agents)


def test_dos_agentes_con_el_mismo_rol_fallan(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(agents, "cto1", name="cto1", role="cto", execution="llm_provider")
    _write_agent(agents, "cto2", name="cto2", role="cto", execution="llm_provider")
    with pytest.raises(ConfigurationError, match="más de un agente"):
        YamlAgentCatalog(agents)


# --- prompt.md ausente ------------------------------------------------------


def test_un_agente_llm_sin_prompt_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(agents, "cto", role="cto", execution="llm_provider", prompt=None)
    with pytest.raises(ConfigurationError, match="Falta el prompt"):
        YamlAgentCatalog(agents)


def test_un_agente_de_claude_code_no_necesita_prompt(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(
        agents, "developer", role="developer", execution="claude_code_adapter", prompt=None
    )
    catalogo = YamlAgentCatalog(agents)
    definicion = catalogo.get(AgentRole.DEVELOPER)
    assert definicion is not None
    assert definicion.prompt is None


def test_un_prompt_vacio_falla(tmp_path: Path) -> None:
    agents = tmp_path / "agents"
    _write_agent(agents, "cto", role="cto", execution="llm_provider", prompt="   \n")
    with pytest.raises(ConfigurationError, match="vacío"):
        YamlAgentCatalog(agents)
