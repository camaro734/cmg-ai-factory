"""El almacén de reasignaciones de equipo (ADR 0021) es estado de runtime.

Como todo estado de runtime de la fábrica: escritura atómica con permisos
restrictivos, y un fichero ilegible, ajeno o con entradas corruptas se degrada a
"sin reasignaciones" con un aviso — nunca impide arrancar, porque los
`agent.yaml` versionados siempre son un punto de partida válido.
"""

from __future__ import annotations

import json
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.entities.agent import AgentRole
from app.infrastructure.config_files.yaml_agent_catalog import TeamOverride, YamlAgentCatalog
from app.infrastructure.state.file_team_overrides import FileTeamOverrides

AHORA = datetime(2026, 8, 6, 12, 0, tzinfo=UTC)
REPO_AGENTS = Path(__file__).resolve().parents[2] / "agents"


@pytest.fixture
def store(tmp_path: Path) -> FileTeamOverrides:
    return FileTeamOverrides(tmp_path / "team" / "overrides.json")


def test_sin_fichero_no_hay_reasignaciones(store: FileTeamOverrides) -> None:
    assert store.load() == {}


def test_ida_y_vuelta(store: FileTeamOverrides) -> None:
    store.replace_all(
        {
            AgentRole.REVIEWER: TeamOverride(provider="gemini", model="gemini-3.5-flash"),
            AgentRole.CTO: TeamOverride(provider="openai", model="gpt-5.5-pro"),
        },
        now=AHORA,
    )
    cargadas = store.load()
    assert cargadas[AgentRole.REVIEWER] == TeamOverride(provider="gemini", model="gemini-3.5-flash")
    assert cargadas[AgentRole.CTO] == TeamOverride(provider="openai", model="gpt-5.5-pro")


def test_reemplazar_con_vacio_borra_todo(store: FileTeamOverrides) -> None:
    store.replace_all({AgentRole.REVIEWER: TeamOverride(provider="gemini", model="g")}, now=AHORA)
    store.replace_all({}, now=AHORA)
    assert store.load() == {}


def test_permisos_restrictivos(store: FileTeamOverrides, tmp_path: Path) -> None:
    store.replace_all({AgentRole.REVIEWER: TeamOverride(provider="gemini", model="g")}, now=AHORA)
    fichero = tmp_path / "team" / "overrides.json"
    assert stat.S_IMODE(fichero.stat().st_mode) == 0o600
    assert stat.S_IMODE(fichero.parent.stat().st_mode) == 0o700


def test_fichero_corrupto_se_degrada_a_vacio(store: FileTeamOverrides, tmp_path: Path) -> None:
    fichero = tmp_path / "team" / "overrides.json"
    fichero.parent.mkdir(parents=True)
    fichero.write_text("esto no es json", encoding="utf-8")
    assert store.load() == {}


def test_fichero_ajeno_se_degrada_a_vacio(store: FileTeamOverrides, tmp_path: Path) -> None:
    fichero = tmp_path / "team" / "overrides.json"
    fichero.parent.mkdir(parents=True)
    fichero.write_text(json.dumps({"managed_by": "otro", "overrides": {}}), encoding="utf-8")
    assert store.load() == {}


def test_entrada_con_rol_desconocido_se_descarta(store: FileTeamOverrides, tmp_path: Path) -> None:
    fichero = tmp_path / "team" / "overrides.json"
    fichero.parent.mkdir(parents=True)
    fichero.write_text(
        json.dumps(
            {
                "managed_by": "cmg-ai-factory",
                "version": 1,
                "overrides": {
                    "rol-inventado": {"provider": "openai", "model": "x"},
                    "reviewer": {"provider": "gemini", "model": "gemini-3.5-flash"},
                    "cto": "no soy un mapa",
                },
            }
        ),
        encoding="utf-8",
    )
    cargadas = store.load()
    assert set(cargadas) == {AgentRole.REVIEWER}


class TestAplicacionEnElCatalogo:
    def test_el_catalogo_aplica_las_reasignaciones(self, store: FileTeamOverrides) -> None:
        store.replace_all(
            {AgentRole.REVIEWER: TeamOverride(provider="openai", model="gpt-5.6")}, now=AHORA
        )
        catalogo = YamlAgentCatalog(REPO_AGENTS, overrides_source=store.load)
        reviewer = catalogo.get(AgentRole.REVIEWER)
        assert reviewer is not None
        assert reviewer.agent.provider == "openai"
        assert reviewer.agent.model == "gpt-5.6"

    def test_un_proveedor_desconocido_se_descarta_sin_romper_la_carga(
        self, store: FileTeamOverrides
    ) -> None:
        """Un proveedor que el resolver no sabe cablear rompería la fábrica si
        se aplicara; se descarta y el rol se queda con su base versionada."""
        store.replace_all(
            {AgentRole.REVIEWER: TeamOverride(provider="proveedor-x", model="m")}, now=AHORA
        )
        catalogo = YamlAgentCatalog(REPO_AGENTS, overrides_source=store.load)
        reviewer = catalogo.get(AgentRole.REVIEWER)
        assert reviewer is not None
        assert reviewer.agent.provider == "gemini"

    def test_un_valor_con_espacios_se_descarta(self, store: FileTeamOverrides) -> None:
        store.replace_all(
            {AgentRole.REVIEWER: TeamOverride(provider="openai", model="gpt 5")}, now=AHORA
        )
        catalogo = YamlAgentCatalog(REPO_AGENTS, overrides_source=store.load)
        reviewer = catalogo.get(AgentRole.REVIEWER)
        assert reviewer is not None
        assert reviewer.agent.provider == "gemini"

    def test_sin_fuente_de_reasignaciones_el_catalogo_es_la_base(self) -> None:
        catalogo = YamlAgentCatalog(REPO_AGENTS)
        reviewer = catalogo.get(AgentRole.REVIEWER)
        assert reviewer is not None
        assert reviewer.agent.provider == "gemini"
