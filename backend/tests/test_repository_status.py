"""Tests del inspector de repositorios.

Todos operan sobre repositorios Git desechables. **Ninguno toca los
repositorios reales de ERP ni de telemetría**, ni hace red.

`ALLOWED_ROOT` se reubica en tmp_path para poder construir `ProjectMetadata`
reales apuntando a los repositorios de prueba: así se ejercita la entidad de
verdad en lugar de un doble.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.project_capabilities import ProjectCapabilities
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.infrastructure.git import local_repository_inspector
from app.infrastructure.git.local_repository_inspector import (
    ALLOWED_SUBCOMMANDS,
    GitCommandNotAllowedError,
    LocalRepositoryInspector,
)

REPOSITORIO = "git@github-test:owner/repo.git"

GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


@pytest.fixture(autouse=True)
def raiz_permitida(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        env={**os.environ, **GIT_IDENTITY},
    )


def _project(local_path: Path, *, default_branch: str = "main") -> ProjectMetadata:
    return ProjectMetadata(
        key=ProjectKey.FACTORY,
        name="Proyecto de prueba",
        local_path=local_path,
        workspace_path=local_path,
        repository=REPOSITORIO,
        default_branch=default_branch,
        capabilities=ProjectCapabilities(frozenset()),
    )


def _repo_con_remoto(tmp_path: Path, *, remote: str = REPOSITORIO) -> Path:
    """Repositorio local con un 'origin' declarado y su rama remota simulada.

    La referencia refs/remotes/origin/main se crea localmente, sin red: es lo
    que haría un `fetch` previo, y permite comprobar ahead/behind.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("uno\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "inicial")
    _git(repo, "remote", "add", "origin", remote)
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


# --- Casos degradados ------------------------------------------------------


def test_ruta_inexistente(tmp_path: Path) -> None:
    status = LocalRepositoryInspector().inspect(_project(tmp_path / "no-existe"))

    assert status.exists is False
    assert status.is_git_repository is False
    assert status.warnings
    assert status.current_branch is None


def test_carpeta_que_no_es_repositorio_git(tmp_path: Path) -> None:
    carpeta = tmp_path / "suelta"
    carpeta.mkdir()

    status = LocalRepositoryInspector().inspect(_project(carpeta))

    assert status.exists is True
    assert status.is_git_repository is False
    assert any("no es un repositorio Git" in w for w in status.warnings)


# --- Repositorio sano ------------------------------------------------------


def test_repositorio_limpio(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path)

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.exists is True
    assert status.is_git_repository is True
    assert status.current_branch == "main"
    assert status.is_clean is True
    assert status.is_on_default_branch is True
    assert status.remote_matches_catalog is True
    assert status.warnings == ()


def test_repositorio_con_cambios_sin_confirmar(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path)
    (repo / "README.md").write_text("modificado\n", encoding="utf-8")

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.is_clean is False


def test_rama_distinta_de_la_principal(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path)
    _git(repo, "checkout", "-qb", "ai/feat/algo")

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.current_branch == "ai/feat/algo"
    assert status.is_on_default_branch is False


def test_remoto_distinto_del_catalogo(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path, remote="git@github-otro:owner/otro.git")

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.remote_matches_catalog is False
    assert any("no coincide" in w for w in status.warnings)


def test_el_warning_de_remoto_no_revela_la_url(tmp_path: Path) -> None:
    otro = "git@github-secreto:owner/repo-privado.git"
    repo = _repo_con_remoto(tmp_path, remote=otro)

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert all(otro not in w for w in status.warnings)


# --- ahead / behind --------------------------------------------------------


def test_ahead_behind_calculable(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path)
    (repo / "nuevo.txt").write_text("dos\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "segundo")

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.ahead == 1
    assert status.behind == 0


def test_ahead_behind_sin_referencia_remota_no_falla(tmp_path: Path) -> None:
    """Sin refs/remotes/origin/<rama> no se puede calcular: warning, no excepción."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("uno\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "inicial")

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.ahead is None
    assert status.behind is None
    assert any("ahead/behind" in w for w in status.warnings)
    assert status.is_git_repository is True


def test_sin_remoto_configurado_no_falla(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("uno\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "inicial")

    status = LocalRepositoryInspector().inspect(_project(repo))

    assert status.remote_matches_catalog is None
    assert any("origin" in w for w in status.warnings)


# --- Garantías de solo lectura --------------------------------------------


def test_solo_se_permiten_subcomandos_de_lectura() -> None:
    prohibidos = {"fetch", "pull", "push", "checkout", "clone", "commit", "reset", "worktree"}

    assert ALLOWED_SUBCOMMANDS.isdisjoint(prohibidos)


def test_un_subcomando_no_permitido_lanza(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path)

    with pytest.raises(GitCommandNotAllowedError):
        LocalRepositoryInspector()._run(repo, "fetch", "origin")


def test_la_inspeccion_no_ejecuta_operaciones_de_escritura_ni_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se registran todos los subcomandos invocados durante una inspección."""
    repo = _repo_con_remoto(tmp_path)
    invocados: list[str] = []
    original = subprocess.run

    def _espia(args: list[str], **kwargs: object) -> object:
        invocados.append(args[1])
        return original(args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(local_repository_inspector.subprocess, "run", _espia)

    LocalRepositoryInspector().inspect(_project(repo))

    assert invocados, "No se ha invocado ningún subcomando de git."
    assert set(invocados) <= ALLOWED_SUBCOMMANDS


def test_la_inspeccion_no_modifica_el_repositorio(tmp_path: Path) -> None:
    repo = _repo_con_remoto(tmp_path)
    antes = subprocess.run(
        ["git", "status", "--porcelain=v1", "--branch"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    head_antes = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout

    LocalRepositoryInspector().inspect(_project(repo))

    despues = subprocess.run(
        ["git", "status", "--porcelain=v1", "--branch"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    head_despues = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout

    assert antes == despues
    assert head_antes == head_despues


def test_el_entorno_impide_conexiones_de_red() -> None:
    env = local_repository_inspector._read_only_env()

    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ASKPASS"] == ""
    assert env["GIT_SSH_COMMAND"] == "false"
