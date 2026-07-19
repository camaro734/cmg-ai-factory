"""`LocalGitPublisher` de extremo a extremo: commit, push y sus protecciones.

Todo ocurre sobre repositorios Git reales en `tmp_path`, incluido el "remoto":
un repositorio `--bare` en disco, nunca una URL de red. Así se ejercita el
`git push` de verdad —identidad, ramas, remoto reutilizado— sin que el test
dependa de ninguna credencial ni de la red.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.core import config as core_config
from app.domain.ports.git_publisher import GitPublishError
from app.infrastructure.git.git_publisher import LocalGitPublisher
from app.infrastructure.git.local_workspace_git import LocalWorkspaceGit
from tests.conftest import git

RAMA = "ai/task/entrega"


@pytest.fixture(autouse=True)
def _permitir_tmp_path_como_area_gestionada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`AGENT_WRITABLE_ROOTS` es fijo (`/opt/cmg-ai-factory/...`) por diseño.

    Se reubica para que el confinamiento de `commit_all` se pueda comprobar de
    verdad sobre `tmp_path`, igual que otros tests reubican `ALLOWED_ROOT`.
    """
    monkeypatch.setattr(core_config, "AGENT_WRITABLE_ROOTS", (tmp_path,))


@pytest.fixture
def home_del_publicador(tmp_path: Path) -> Path:
    """HOME del publicador, con la identidad ya preparada (como haría un admin)."""
    home = tmp_path / "git-home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = CMG AI Factory\n\temail = ai-factory@example.invalid\n",
        encoding="utf-8",
    )
    return home


@pytest.fixture
def publicador(home_del_publicador: Path) -> LocalGitPublisher:
    return LocalGitPublisher(home=home_del_publicador, path="/usr/local/bin:/usr/bin:/bin")


@pytest.fixture
def repositorio_con_remoto(tmp_path: Path) -> Path:
    """Repositorio con un 'origin' real: un `--bare` local, no una URL de red."""
    bare = tmp_path / "remoto.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(bare)],
        check=True,
        capture_output=True,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("contenido\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "inicial")
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "origin", "main")
    return repo


@pytest.fixture
def workspace_en_rama_ai(repositorio_con_remoto: Path, tmp_path: Path) -> Path:
    """Worktree real en `ai/task/entrega`, creado igual que el Workspace Manager."""
    destino = tmp_path / "workspaces" / "entrega"
    LocalWorkspaceGit().add_worktree(repositorio_con_remoto, destino, RAMA, "main")
    return destino


# --- Commit -------------------------------------------------------------


def test_commit_all_confirma_los_cambios_y_devuelve_un_hash(
    publicador: LocalGitPublisher, workspace_en_rama_ai: Path
) -> None:
    (workspace_en_rama_ai / "nuevo.txt").write_text("hola\n", encoding="utf-8")

    hash_corto = publicador.commit_all(
        workspace_path=workspace_en_rama_ai, branch=RAMA, message="mensaje de prueba"
    )

    assert hash_corto
    real = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=workspace_en_rama_ai,
        capture_output=True,
        text=True,
        check=True,
    )
    assert hash_corto == real.stdout.strip()

    estado = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=workspace_en_rama_ai,
        capture_output=True,
        text=True,
        check=True,
    )
    assert estado.stdout.strip() == ""


def test_commit_all_rechaza_una_rama_que_no_es_ai(
    publicador: LocalGitPublisher, workspace_en_rama_ai: Path
) -> None:
    (workspace_en_rama_ai / "nuevo.txt").write_text("hola\n", encoding="utf-8")

    with pytest.raises(GitPublishError, match="ai/"):
        publicador.commit_all(workspace_path=workspace_en_rama_ai, branch="main", message="m")


def test_commit_all_rechaza_si_la_rama_no_coincide_con_la_actual(
    publicador: LocalGitPublisher, workspace_en_rama_ai: Path
) -> None:
    (workspace_en_rama_ai / "nuevo.txt").write_text("hola\n", encoding="utf-8")

    with pytest.raises(GitPublishError, match="no está en la rama"):
        publicador.commit_all(
            workspace_path=workspace_en_rama_ai, branch="ai/otra/rama", message="m"
        )


def test_commit_all_rechaza_si_no_hay_cambios(
    publicador: LocalGitPublisher, workspace_en_rama_ai: Path
) -> None:
    with pytest.raises(GitPublishError, match="No hay cambios"):
        publicador.commit_all(workspace_path=workspace_en_rama_ai, branch=RAMA, message="m")


def test_commit_all_rechaza_un_workspace_fuera_del_area_gestionada(
    publicador: LocalGitPublisher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reubicar el área gestionada a otro sitio deja `tmp_path` fuera."""
    monkeypatch.setattr(core_config, "AGENT_WRITABLE_ROOTS", (tmp_path / "otro-sitio",))

    fuera = tmp_path / "workspaces" / "entrega"
    fuera.mkdir(parents=True)

    with pytest.raises(GitPublishError, match="área gestionada"):
        publicador.commit_all(workspace_path=fuera, branch=RAMA, message="m")


# --- Push -----------------------------------------------------------------


def test_push_branch_sube_la_rama_al_remoto_configurado(
    publicador: LocalGitPublisher,
    repositorio_con_remoto: Path,
    workspace_en_rama_ai: Path,
) -> None:
    (workspace_en_rama_ai / "nuevo.txt").write_text("hola\n", encoding="utf-8")
    publicador.commit_all(workspace_path=workspace_en_rama_ai, branch=RAMA, message="m")

    publicador.push_branch(repository=repositorio_con_remoto, branch=RAMA)

    remoto = repositorio_con_remoto.parent / "remoto.git"
    ramas = subprocess.run(
        ["git", "branch", "--list", RAMA],
        cwd=remoto,
        capture_output=True,
        text=True,
        check=True,
    )
    assert RAMA in ramas.stdout


def test_push_branch_rechaza_una_rama_que_no_es_ai(
    publicador: LocalGitPublisher, repositorio_con_remoto: Path
) -> None:
    """Ni siquiera se comprueba el remoto: se rechaza antes de tocar nada."""
    with pytest.raises(GitPublishError, match="ai/"):
        publicador.push_branch(repository=repositorio_con_remoto, branch="main")


def test_push_branch_falla_sin_remoto_origin_configurado(
    publicador: LocalGitPublisher, tmp_path: Path
) -> None:
    repo = tmp_path / "repo-sin-remoto"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "inicial")
    git(repo, "branch", RAMA)

    with pytest.raises(GitPublishError, match="remoto 'origin'"):
        publicador.push_branch(repository=repo, branch=RAMA)


def test_push_branch_falla_si_el_remoto_rechaza(
    publicador: LocalGitPublisher,
    repositorio_con_remoto: Path,
    workspace_en_rama_ai: Path,
) -> None:
    """Un `pre-receive` que rechaza simula un fallo de autorización en el remoto."""
    (workspace_en_rama_ai / "nuevo.txt").write_text("hola\n", encoding="utf-8")
    publicador.commit_all(workspace_path=workspace_en_rama_ai, branch=RAMA, message="m")

    hooks = repositorio_con_remoto.parent / "remoto.git" / "hooks"
    hook = hooks / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    with pytest.raises(GitPublishError, match="No se ha podido subir"):
        publicador.push_branch(repository=repositorio_con_remoto, branch=RAMA)


def test_push_branch_nunca_usa_force() -> None:
    """Defensa estructural: `--force` no puede aparecer en el módulo."""
    codigo = Path("app/infrastructure/git/git_publisher.py")
    contenido = (Path(__file__).resolve().parents[1] / codigo).read_text(encoding="utf-8")
    assert "--force" not in contenido
