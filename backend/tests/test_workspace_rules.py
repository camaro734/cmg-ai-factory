"""Reglas puras del Workspace Manager. Sin disco, sin git, sin red."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError
from app.domain.services import workspace_rules

# --- Ramas ai/* -------------------------------------------------------------


@pytest.mark.parametrize(
    "rama",
    ["ai/feat/algo", "ai/fix/bug-123", "ai/chore/v1.2", "ai/feat/a"],
)
def test_ramas_validas(rama: str) -> None:
    assert AiBranch(rama).value == rama


@pytest.mark.parametrize(
    "rama",
    [
        "main",
        "feature/algo",
        "AI/feat/algo",
        "ai/",
        "ai//doble",
        "ai/feat/..",
        "ai/feat/x.lock",
        "ai/feat/con espacio",
        "ai/feat/-empieza-por-guion",
        "ai/feat/$(whoami)",
        "ai/feat/x;rm -rf /",
        "ai/-flag",
    ],
)
def test_ramas_rechazadas(rama: str) -> None:
    with pytest.raises(DomainValidationError):
        AiBranch(rama)


def test_rama_demasiado_larga() -> None:
    with pytest.raises(DomainValidationError):
        AiBranch("ai/feat/" + "x" * 200)


# --- Identificador ----------------------------------------------------------


def test_identificador_es_determinista() -> None:
    rama = AiBranch("ai/feat/workspace-manager")
    primero = workspace_rules.build_workspace_id(ProjectKey.FACTORY, rama)
    segundo = workspace_rules.build_workspace_id(ProjectKey.FACTORY, rama)
    assert primero == segundo


def test_identificador_incluye_proyecto_slug_y_hash() -> None:
    id_ = workspace_rules.build_workspace_id(ProjectKey.ERP, AiBranch("ai/feat/algo"))
    proyecto, slug, hash_ = id_.value.split("--")

    assert proyecto == "erp"
    assert slug == "feat-algo"
    assert len(hash_) == workspace_rules.BRANCH_HASH_LENGTH


def test_ramas_con_mismo_slug_no_colisionan() -> None:
    """El motivo de existir del hash: 'ai/feat/x' y 'ai/feat-x' dan el mismo slug."""
    uno = workspace_rules.build_workspace_id(ProjectKey.ERP, AiBranch("ai/feat/x"))
    otro = workspace_rules.build_workspace_id(ProjectKey.ERP, AiBranch("ai/feat-x"))

    assert uno.value.split("--")[1] == otro.value.split("--")[1]
    assert uno != otro


def test_proyectos_distintos_dan_identificadores_distintos() -> None:
    rama = AiBranch("ai/feat/algo")
    assert workspace_rules.build_workspace_id(
        ProjectKey.ERP, rama
    ) != workspace_rules.build_workspace_id(ProjectKey.TELEMETRY, rama)


def test_rama_muy_larga_produce_identificador_manejable() -> None:
    rama = AiBranch("ai/feat/" + "segmento-largo-" * 6 + "final")
    id_ = workspace_rules.build_workspace_id(ProjectKey.ERP, rama)
    assert len(id_.value.split("--")[1]) <= workspace_rules.MAX_SLUG_LENGTH


@pytest.mark.parametrize(
    "valor",
    [
        "../escape",
        "erp--slug--NOHEX1234567",
        "erp--slug",
        "erp/slug/abc123456789",
        "erp--slug--abc",
        "",
        "erp--..--abc123456789",
    ],
)
def test_identificadores_mal_formados_se_rechazan(valor: str) -> None:
    """El identificador llega por URL y se usa como nombre de directorio."""
    with pytest.raises(DomainValidationError):
        WorkspaceId(valor)


# --- Contención de rutas ----------------------------------------------------


def test_ruta_dentro_del_area(tmp_path: Path) -> None:
    raiz = tmp_path / "workspaces"
    assert workspace_rules.is_within(raiz / "uno", raiz)


@pytest.mark.parametrize(
    "relativa",
    ["..", "../fuera", "../../etc", "."],
)
def test_ruta_fuera_del_area(tmp_path: Path, relativa: str) -> None:
    raiz = tmp_path / "workspaces"
    assert not workspace_rules.is_within(raiz / relativa, raiz)


def test_la_propia_raiz_no_cuenta_como_dentro(tmp_path: Path) -> None:
    """Borrar el propio workspace_path del proyecto nunca es válido."""
    raiz = tmp_path / "workspaces"
    assert not workspace_rules.is_within(raiz, raiz)


def test_enlace_simbolico_que_apunta_fuera_no_cuela(tmp_path: Path) -> None:
    """Se resuelve ANTES de comparar: un enlace no debe servir de escape."""
    raiz = tmp_path / "workspaces"
    raiz.mkdir()
    fuera = tmp_path / "otro-sitio"
    fuera.mkdir()
    (raiz / "parece-mio").symlink_to(fuera)

    assert not workspace_rules.is_within(raiz / "parece-mio", raiz)


def test_directorio_del_workspace_cuelga_del_area(tmp_path: Path) -> None:
    id_ = workspace_rules.build_workspace_id(ProjectKey.ERP, AiBranch("ai/feat/algo"))
    destino = workspace_rules.workspace_directory(tmp_path, id_)

    assert destino.name == id_.value
    assert workspace_rules.is_within(destino, tmp_path)


@pytest.mark.parametrize(
    ("rama", "esperado"),
    [("ai/feat/x", True), ("main", False), ("feature/x", False), (None, False)],
)
def test_deteccion_de_rama_ai(rama: str | None, esperado: bool) -> None:
    assert workspace_rules.is_ai_branch(rama) is esperado


# --- Deriva tolerada del origen ----------------------------------------------


def test_la_deriva_de_los_agent_yaml_no_bloquea() -> None:
    """La interfaz de equipo reescribe estos ficheros en runtime (ADR 0018)."""
    sucias = ("agents/cto/agent.yaml", "agents/developer/agent.yaml")
    assert workspace_rules.blocking_dirty_paths(sucias) == ()


def test_cualquier_otra_ruta_sucia_bloquea() -> None:
    sucias = ("agents/cto/agent.yaml", "backend/app/main.py")
    assert workspace_rules.blocking_dirty_paths(sucias) == ("backend/app/main.py",)


@pytest.mark.parametrize(
    "ruta",
    [
        "agents/cto/prompt.md",  # gestionado a mano, no por la interfaz
        "agents/agent.yaml",  # fuera de un directorio de rol
        "agents/cto/otro/agent.yaml",  # demasiado profundo
        "otros/agents/cto/agent.yaml",  # no cuelga de agents/
        '"agents/cto/agent.yaml"',  # entrecomillado por git: estado raro, bloquea
    ],
)
def test_las_variantes_parecidas_no_se_toleran(ruta: str) -> None:
    assert workspace_rules.blocking_dirty_paths((ruta,)) == (ruta,)


def test_sin_rutas_enumeradas_no_decide_esta_regla() -> None:
    """La tupla vacía devuelve vacío: el bloqueo del estado desconocido es del caso de uso."""
    assert workspace_rules.blocking_dirty_paths(()) == ()
