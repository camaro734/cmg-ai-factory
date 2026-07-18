"""Tests de scripts/preflight.sh.

Todos operan sobre repositorios Git desechables creados en tmp_path. Nunca
tocan los proyectos ERP ni telemetría, ni ningún repositorio real.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PREFLIGHT = REPO_ROOT / "scripts" / "preflight.sh"

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        env={**os.environ, **GIT_IDENTITY},
    )


def _make_repo(tmp_path: Path, branch: str = "ai/test/scaffold") -> Path:
    """Repositorio de pruebas aislado con un commit y la rama indicada."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README.md").write_text("repositorio de pruebas\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "inicial")
    _git(repo, "checkout", "-qb", branch)
    return repo


def _run(repo: Path, *, fake_user: str | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if fake_user is not None:
        # Se antepone un 'whoami' falso al PATH para poder probar la guarda de
        # root sin necesitar privilegios reales.
        fake_bin = repo.parent / "fakebin"
        fake_bin.mkdir(exist_ok=True)
        whoami = fake_bin / "whoami"
        whoami.write_text(f"#!/bin/sh\necho {fake_user}\n", encoding="utf-8")
        whoami.chmod(0o755)
        env["PATH"] = f"{fake_bin}:{env['PATH']}"

    return subprocess.run(
        [str(PREFLIGHT), str(repo)],
        capture_output=True,
        text=True,
        env=env,
    )


def test_bloquea_ejecucion_como_root(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)

    result = _run(repo, fake_user="root")

    assert result.returncode == 1
    assert "BLOQUEADO" in result.stdout
    assert "root" in result.stdout


def test_bloquea_rama_que_no_empieza_por_ai(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, branch="feature/algo")

    result = _run(repo)

    assert result.returncode == 1
    assert "BLOQUEADO" in result.stdout
    assert "ai/*" in result.stdout


def test_acepta_rama_ai(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, branch="ai/feat/algo")

    result = _run(repo)

    assert result.returncode == 0
    assert "BLOQUEADO" not in result.stdout
    assert "Preflight finalizado" in result.stdout


def test_no_se_detecta_a_si_mismo(tmp_path: Path) -> None:
    """El propio script contiene los patrones: no debe dispararse por ello."""
    repo = _make_repo(tmp_path)
    scripts = repo / "scripts"
    scripts.mkdir()
    shutil.copy(PREFLIGHT, scripts / "preflight.sh")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "copia del preflight")

    result = _run(repo)

    assert result.returncode == 0
    assert "referencia peligrosa" not in result.stdout
    assert "No se han encontrado los patrones básicos de producción." in result.stdout


@pytest.mark.parametrize(
    "pattern",
    ["213.210.20.183", "api.sdelsol.com", "StrictHostKeyChecking=no", "rsync --delete"],
)
def test_detecta_referencia_peligrosa_en_fichero_versionado(tmp_path: Path, pattern: str) -> None:
    repo = _make_repo(tmp_path)
    (repo / "deploy.sh").write_text(f"# {pattern}\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "fichero con referencia peligrosa")

    result = _run(repo)

    assert "AVISO: se ha detectado referencia peligrosa" in result.stdout
    assert pattern in result.stdout
    assert "PRECAUCIÓN" in result.stdout


def test_sigue_detectando_aunque_exista_el_propio_preflight(tmp_path: Path) -> None:
    """La exclusión del script no debe silenciar coincidencias reales."""
    repo = _make_repo(tmp_path)
    scripts = repo / "scripts"
    scripts.mkdir()
    shutil.copy(PREFLIGHT, scripts / "preflight.sh")
    (repo / "deploy.sh").write_text("ssh root@servidor-real\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "preflight y referencia real")

    result = _run(repo)

    assert "referencia peligrosa: root@" in result.stdout
    assert "PRECAUCIÓN" in result.stdout
