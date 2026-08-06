"""La reasignación de la plantilla nunca toca el árbol desplegable (ADR 0021).

El contrato del adaptador tras sacar las reasignaciones de los `agent.yaml`:

- Reasignar persiste en el fichero de `state/` y recarga el catálogo, que
  aplica la reasignación por encima de la base versionada.
- Los `agent.yaml` quedan byte a byte como estaban: el checkout sigue limpio y
  el `merge --ff-only` del autodespliegue no puede chocar con ellos.
- El rollback restaura el mapa de reasignaciones anterior, no un fichero YAML.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.ports.team_roster import TeamRosterError
from app.infrastructure.config_files.yaml_agent_catalog import YamlAgentCatalog
from app.infrastructure.config_files.yaml_team_roster import YamlTeamRoster
from app.infrastructure.state.file_team_overrides import FileTeamOverrides

REPO_AGENTS = Path(__file__).resolve().parents[2] / "agents"


@pytest.fixture
def agents_dir(tmp_path: Path) -> Path:
    """Copia real de agents/ para poder afirmar que NADIE la modifica."""
    destino = tmp_path / "agents"
    shutil.copytree(REPO_AGENTS, destino)
    return destino


@pytest.fixture
def overrides(tmp_path: Path) -> FileTeamOverrides:
    return FileTeamOverrides(tmp_path / "state" / "team" / "overrides.json")


def _snapshot(agents_dir: Path) -> dict[Path, bytes]:
    return {ruta: ruta.read_bytes() for ruta in sorted(agents_dir.rglob("*")) if ruta.is_file()}


def _catalog(agents_dir: Path, overrides: FileTeamOverrides) -> YamlAgentCatalog:
    return YamlAgentCatalog(agents_dir, overrides_source=overrides.load)


def test_reassign_persiste_recarga_y_no_toca_los_yaml(
    agents_dir: Path, overrides: FileTeamOverrides
) -> None:
    antes = _snapshot(agents_dir)
    catalog = _catalog(agents_dir, overrides)
    reloads: list[int] = []
    roster = YamlTeamRoster(catalog, overrides, lambda: reloads.append(1))

    updated = roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt-5.6")

    assert updated.provider == "openai"
    assert updated.model == "gpt-5.6"
    assert reloads == [1]
    # El catálogo recargado lo refleja.
    assert catalog.get(AgentRole.REVIEWER).agent.provider == "openai"  # type: ignore[union-attr]
    # Y quedó persistido en el almacén de reasignaciones...
    guardadas = overrides.load()
    assert guardadas[AgentRole.REVIEWER].provider == "openai"
    assert guardadas[AgentRole.REVIEWER].model == "gpt-5.6"
    # ...sin tocar ni un byte del árbol desplegable.
    assert _snapshot(agents_dir) == antes


def test_la_reasignacion_sobrevive_a_una_recarga_del_catalogo(
    agents_dir: Path, overrides: FileTeamOverrides
) -> None:
    """La reasignación es estado persistente, no un parche en memoria: un
    catálogo construido de cero desde el mismo almacén la vuelve a aplicar."""
    catalog = _catalog(agents_dir, overrides)
    roster = YamlTeamRoster(catalog, overrides, lambda: None)
    roster.reassign(AgentRole.REVIEWER, provider="kimi", model="kimi-k2.5")

    catalog.reload()
    assert catalog.get(AgentRole.REVIEWER).agent.model == "kimi-k2.5"  # type: ignore[union-attr]

    reconstruido = _catalog(agents_dir, overrides)
    assert reconstruido.get(AgentRole.REVIEWER).agent.provider == "kimi"  # type: ignore[union-attr]


def test_reassign_conserva_las_reasignaciones_de_otros_roles(
    agents_dir: Path, overrides: FileTeamOverrides
) -> None:
    catalog = _catalog(agents_dir, overrides)
    roster = YamlTeamRoster(catalog, overrides, lambda: None)

    roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt-5.6")
    roster.reassign(AgentRole.SECURITY, provider="gemini", model="gemini-3.5-pro")

    guardadas = overrides.load()
    assert guardadas[AgentRole.REVIEWER].provider == "openai"
    assert guardadas[AgentRole.SECURITY].provider == "gemini"


def test_reassign_revierte_si_la_recarga_falla(
    agents_dir: Path, overrides: FileTeamOverrides
) -> None:
    antes = _snapshot(agents_dir)
    catalog = _catalog(agents_dir, overrides)

    def boom() -> None:
        raise RuntimeError("recarga fallida")

    roster = YamlTeamRoster(catalog, overrides, boom)

    with pytest.raises(TeamRosterError):
        roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt-5.6")

    # Almacén sin la reasignación, catálogo con el proveedor anterior y árbol
    # intacto.
    assert AgentRole.REVIEWER not in overrides.load()
    assert catalog.get(AgentRole.REVIEWER).agent.provider == "gemini"  # type: ignore[union-attr]
    assert _snapshot(agents_dir) == antes


def test_el_rollback_restaura_la_reasignacion_anterior_del_rol(
    agents_dir: Path, overrides: FileTeamOverrides
) -> None:
    """Si el rol ya tenía una reasignación, el rollback vuelve a ELLA, no a la
    base versionada."""
    catalog = _catalog(agents_dir, overrides)
    roster = YamlTeamRoster(catalog, overrides, lambda: None)
    roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt-5.6")

    fallos = iter([True])

    def boom_una_vez() -> None:
        if next(fallos, False):
            raise RuntimeError("recarga fallida")

    roster_fragil = YamlTeamRoster(catalog, overrides, boom_una_vez)
    with pytest.raises(TeamRosterError):
        roster_fragil.reassign(AgentRole.REVIEWER, provider="kimi", model="kimi-k2.5")

    assert overrides.load()[AgentRole.REVIEWER].model == "gpt-5.6"
    assert catalog.get(AgentRole.REVIEWER).agent.provider == "openai"  # type: ignore[union-attr]


def test_reassign_rechaza_valores_con_espacios_sin_escribir(
    agents_dir: Path, overrides: FileTeamOverrides
) -> None:
    antes = _snapshot(agents_dir)
    catalog = _catalog(agents_dir, overrides)
    roster = YamlTeamRoster(catalog, overrides, lambda: None)

    with pytest.raises(TeamRosterError):
        roster.reassign(AgentRole.REVIEWER, provider="openai", model="gpt 5 6")

    assert overrides.load() == {}
    assert _snapshot(agents_dir) == antes


def test_reassign_de_un_rol_sin_declarar_falla_sin_escribir(
    tmp_path: Path, overrides: FileTeamOverrides
) -> None:
    agents = tmp_path / "solo-reviewer"
    shutil.copytree(REPO_AGENTS / "reviewer", agents / "reviewer")
    catalog = _catalog(agents, overrides)
    roster = YamlTeamRoster(catalog, overrides, lambda: None)

    with pytest.raises(TeamRosterError):
        roster.reassign(AgentRole.CTO, provider="openai", model="gpt-5.6")

    assert overrides.load() == {}
