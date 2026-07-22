"""Adaptador YAML de la plantilla: escritura en sitio, recarga y rollback (ADR 0018)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.ports.team_roster import TeamRosterError
from app.infrastructure.config_files.yaml_agent_catalog import YamlAgentCatalog
from app.infrastructure.config_files.yaml_team_roster import YamlTeamRoster

REPO_AGENTS = Path(__file__).resolve().parents[2] / "agents"


@pytest.fixture
def agents_dir(tmp_path: Path) -> Path:
    """Copia real de agents/ sobre la que escribir sin tocar el repositorio."""
    destino = tmp_path / "agents"
    shutil.copytree(REPO_AGENTS, destino)
    return destino


def test_reassign_writes_provider_and_model_and_reloads(agents_dir: Path) -> None:
    catalog = YamlAgentCatalog(agents_dir)
    reloads: list[int] = []
    roster = YamlTeamRoster(catalog, lambda: reloads.append(1))

    updated = roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt-5.6")

    assert updated.provider == "openai"
    assert updated.model == "gpt-5.6"
    assert reloads == [1]
    # El catálogo recargado lo refleja.
    assert catalog.get(AgentRole.REVIEWER).agent.provider == "openai"  # type: ignore[union-attr]
    # Y el fichero en disco también.
    texto = (agents_dir / "reviewer" / "agent.yaml").read_text(encoding="utf-8")
    assert "provider: openai" in texto
    assert "model: gpt-5.6" in texto


def test_reassign_preserves_comments(agents_dir: Path) -> None:
    catalog = YamlAgentCatalog(agents_dir)
    roster = YamlTeamRoster(catalog, lambda: None)

    roster.reassign(AgentRole.REVIEWER, provider="kimi", model="kimi-k2.5")

    texto = (agents_dir / "reviewer" / "agent.yaml").read_text(encoding="utf-8")
    # Un comentario de cabecera del fichero sigue ahí: no fue un volcado YAML.
    assert "# Definición declarativa del agente revisor." in texto


def test_reassign_preserves_inline_comment_on_developer_provider(agents_dir: Path) -> None:
    catalog = YamlAgentCatalog(agents_dir)
    roster = YamlTeamRoster(catalog, lambda: None)

    roster.reassign(AgentRole.DEVELOPER, provider="anthropic", model="claude-nuevo")

    texto = (agents_dir / "developer" / "agent.yaml").read_text(encoding="utf-8")
    # El comentario en línea de la clave provider sobrevive.
    assert "# informativo: modelo que usa Claude Code" in texto
    assert "model: claude-nuevo" in texto


def test_reassign_rolls_back_when_reload_fails(agents_dir: Path) -> None:
    catalog = YamlAgentCatalog(agents_dir)
    reviewer_file = agents_dir / "reviewer" / "agent.yaml"
    original = reviewer_file.read_text(encoding="utf-8")

    def boom() -> None:
        raise RuntimeError("recarga fallida")

    roster = YamlTeamRoster(catalog, boom)

    with pytest.raises(TeamRosterError):
        roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt-5.6")

    # Fichero restaurado byte a byte y catálogo con el proveedor anterior.
    assert reviewer_file.read_text(encoding="utf-8") == original
    assert catalog.get(AgentRole.REVIEWER).agent.provider == "gemini"  # type: ignore[union-attr]


def test_reassign_rejects_value_with_spaces_without_touching_file(agents_dir: Path) -> None:
    catalog = YamlAgentCatalog(agents_dir)
    reviewer_file = agents_dir / "reviewer" / "agent.yaml"
    original = reviewer_file.read_text(encoding="utf-8")
    roster = YamlTeamRoster(catalog, lambda: None)

    with pytest.raises(TeamRosterError):
        roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt 5 6")

    assert reviewer_file.read_text(encoding="utf-8") == original
