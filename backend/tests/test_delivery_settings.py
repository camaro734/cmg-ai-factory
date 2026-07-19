"""Validación de arranque de los ajustes de la Entrega (ADR 0011).

Estructural, sin disco salvo cuando hace falta comprobar que el binario de
GitHub CLI existe y es ejecutable: para eso se fabrica un ejecutable ficticio
en `tmp_path`, nunca se depende de que `gh` esté instalado en la máquina.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def _settings(**overrides: object) -> Settings:
    """Ajustes válidos salvo por lo que el test quiera romper."""
    return Settings(
        api_keys=[{"principal_id": "test", "role": "admin", "key": "k" * 40}],  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )


def _ejecutable_ficticio(ruta: Path) -> Path:
    ruta.write_text(f"#!{sys.executable}\nraise SystemExit(0)\n", encoding="utf-8")
    ruta.chmod(ruta.stat().st_mode | stat.S_IXUSR)
    return ruta


# --- Con la entrega desactivada, no se exige nada ---------------------------


def test_con_la_entrega_desactivada_no_hace_falta_binario_de_gh() -> None:
    ajustes = _settings()

    assert ajustes.delivery_enabled is False
    assert ajustes.delivery_gh_binary_path is None


# --- Con la entrega activada, el binario de gh es obligatorio ---------------


def test_activar_la_entrega_sin_binario_de_gh_impide_arrancar() -> None:
    with pytest.raises(ValidationError, match="AFA_DELIVERY_GH_BINARY_PATH"):
        _settings(delivery_enabled=True)


def test_activar_la_entrega_con_binario_de_gh_declarado_carga(tmp_path: Path) -> None:
    binario = _ejecutable_ficticio(tmp_path / "gh")

    ajustes = _settings(delivery_enabled=True, delivery_gh_binary_path=binario)

    assert ajustes.delivery_enabled is True
    assert ajustes.delivery_gh_binary_path == binario


# --- El binario de gh se valida igual que el de Claude Code -----------------


def test_el_binario_de_gh_debe_ser_una_ruta_absoluta() -> None:
    with pytest.raises(ValidationError, match="absoluta"):
        _settings(delivery_gh_binary_path=Path("gh"))


def test_el_binario_de_gh_debe_existir(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="fichero"):
        _settings(delivery_gh_binary_path=tmp_path / "no-existe-gh")


def test_el_binario_de_gh_debe_ser_ejecutable(tmp_path: Path) -> None:
    no_ejecutable = tmp_path / "gh"
    no_ejecutable.write_text("no soy ejecutable\n", encoding="utf-8")

    with pytest.raises(ValidationError, match="ejecutable"):
        _settings(delivery_gh_binary_path=no_ejecutable)


def test_un_binario_de_gh_valido_se_acepta(tmp_path: Path) -> None:
    binario = _ejecutable_ficticio(tmp_path / "gh")

    ajustes = _settings(delivery_gh_binary_path=binario)

    assert ajustes.delivery_gh_binary_path == binario


# --- El PATH del publicador se valida igual que el del Command Runner ------


def test_el_path_del_publicador_debe_ser_absoluto() -> None:
    with pytest.raises(ValidationError, match="absolutos"):
        _settings(delivery_git_runner_path="relativo")


def test_el_path_del_publicador_por_defecto_es_valido_y_minimo() -> None:
    ajustes = _settings()

    assert ajustes.delivery_git_runner_path == "/usr/local/bin:/usr/bin:/bin"


def test_el_path_del_publicador_rechaza_directorios_de_agentes() -> None:
    with pytest.raises(ValidationError, match="agentes escriben"):
        _settings(delivery_git_runner_path="/opt/cmg-ai-factory/workspaces")
