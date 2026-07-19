"""Cableado de los adaptadores de la Entrega en `app/main.py` (ADR 0011).

Con `AFA_DELIVERY_ENABLED` desactivado (el valor por defecto) se montan los
stubs: sin red, sin GitHub, sin ninguna credencial. Solo con la entrega
activada —y solo entonces— se montan los adaptadores reales, con las rutas
que un administrador preparó en el servidor.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from app.infrastructure.git.git_publisher import LocalGitPublisher
from app.infrastructure.git.github_cli_provider import GitHubCliProvider
from app.infrastructure.git.stubs import GitHubProviderStub, GitPublisherStub
from app.main import create_app


def _ejecutable_ficticio(ruta: Path) -> Path:
    ruta.write_text(f"#!{sys.executable}\nraise SystemExit(0)\n", encoding="utf-8")
    ruta.chmod(ruta.stat().st_mode | stat.S_IXUSR)
    return ruta


def test_con_la_entrega_desactivada_se_montan_los_stubs(auth_env: None) -> None:
    app = create_app()

    assert isinstance(app.state.git_publisher, GitPublisherStub)
    assert isinstance(app.state.git_provider, GitHubProviderStub)


def test_con_la_entrega_activada_se_montan_los_adaptadores_reales(
    auth_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binario = _ejecutable_ficticio(tmp_path / "gh")
    monkeypatch.setenv("AFA_DELIVERY_ENABLED", "true")
    monkeypatch.setenv("AFA_DELIVERY_GH_BINARY_PATH", str(binario))
    monkeypatch.setenv("AFA_DELIVERY_GIT_HOME", str(tmp_path / "git-home"))
    monkeypatch.setenv("AFA_DELIVERY_GH_HOME", str(tmp_path / "gh-home"))

    app = create_app()

    assert isinstance(app.state.git_publisher, LocalGitPublisher)
    assert isinstance(app.state.git_provider, GitHubCliProvider)
