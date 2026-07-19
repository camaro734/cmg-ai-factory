"""El Workspace Manager no sale a la red. Demostración, no promesa.

Se registran TODOS los comandos git invocados durante un ciclo completo
—crear, consultar, listar, eliminar— y se exige que cada uno esté en la lista
blanca. Además se comprueba el entorno con el que se lanzan: aunque se colara un
comando de red, `GIT_SSH_COMMAND=false` haría que fallara en lugar de conectar.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.application.use_cases.workspace_commands import CreateWorkspace, RemoveWorkspace
from app.application.use_cases.workspace_queries import GetWorkspace, ListWorkspaces
from app.core.exceptions import ConflictError
from app.domain.entities.project_metadata import ProjectMetadata
from app.infrastructure.git import local_workspace_git
from app.infrastructure.git.local_workspace_git import (
    ALLOWED_COMMANDS,
    FORBIDDEN_SUBCOMMANDS,
    GitCommandNotAllowedError,
    LocalWorkspaceGit,
)
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry

# Todo lo que implicaría red o reescritura de historia.
COMANDOS_DE_RED = {"fetch", "pull", "push", "clone", "remote", "ls-remote", "submodule"}


@pytest.fixture
def git_espiado(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, str]]]:
    """Registra cada invocación real de git: argumentos y entorno."""
    invocaciones: list[tuple[list[str], dict[str, str]]] = []
    original = subprocess.run

    def espia(argv: Any, **kwargs: Any) -> Any:
        invocaciones.append((list(argv), dict(kwargs.get("env") or {})))
        return original(argv, **kwargs)

    monkeypatch.setattr(local_workspace_git.subprocess, "run", espia)
    return invocaciones


def test_un_ciclo_completo_no_invoca_ningun_comando_de_red(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    git_espiado: list[tuple[list[str], dict[str, str]]],
) -> None:
    creado = crear_workspace.execute("erp", "ai/feat/ciclo", created_by="test-admin")
    GetWorkspace(workspace_git, workspace_registry).execute(creado.record.workspace_id.value)
    ListWorkspaces(workspace_git, workspace_registry).execute()
    eliminar_workspace.execute(creado.record.workspace_id.value)

    assert git_espiado, "No se ha registrado ninguna invocación de git."

    for argv, _ in git_espiado:
        assert argv[0] == "git"
        subcomando = argv[1]
        assert subcomando not in COMANDOS_DE_RED, f"Comando de red invocado: {argv}"
        assert subcomando not in FORBIDDEN_SUBCOMMANDS, f"Comando prohibido: {argv}"

        forma = (subcomando, argv[2]) if subcomando == "worktree" else (subcomando,)
        assert forma in ALLOWED_COMMANDS, f"Forma de comando fuera de la lista blanca: {argv}"


def test_ninguna_invocacion_usa_force(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    git_espiado: list[tuple[list[str], dict[str, str]]],
) -> None:
    creado = crear_workspace.execute("erp", "ai/feat/sin-force", created_by="test-admin")
    eliminar_workspace.execute(creado.record.workspace_id.value)

    for argv, _ in git_espiado:
        assert "--force" not in argv and "-f" not in argv, f"Se ha usado --force: {argv}"


def test_no_se_ejecuta_prune(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    git_espiado: list[tuple[list[str], dict[str, str]]],
) -> None:
    """La limpieza global podría afectar a worktrees que no gestionamos."""
    creado = crear_workspace.execute("erp", "ai/feat/sin-prune", created_by="test-admin")
    eliminar_workspace.execute(creado.record.workspace_id.value)

    assert not any("prune" in argv for argv, _ in git_espiado)


def test_el_entorno_impide_salir_por_ssh(
    crear_workspace: CreateWorkspace,
    git_espiado: list[tuple[list[str], dict[str, str]]],
) -> None:
    crear_workspace.execute("erp", "ai/feat/entorno", created_by="test-admin")

    for argv, env in git_espiado:
        assert env.get("GIT_SSH_COMMAND") == "false", f"Entorno sin blindar: {argv}"
        assert env.get("GIT_TERMINAL_PROMPT") == "0"
        assert env.get("GIT_ASKPASS") == ""


def test_no_se_toca_el_remoto_del_repositorio(
    crear_workspace: CreateWorkspace, proyecto_con_workspaces: ProjectMetadata
) -> None:
    """El remoto declarado sigue igual: nadie lo consulta ni lo reescribe."""
    antes = subprocess.run(
        ["git", "remote", "-v"],
        cwd=proyecto_con_workspaces.local_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    crear_workspace.execute("erp", "ai/feat/remoto", created_by="test-admin")

    despues = subprocess.run(
        ["git", "remote", "-v"],
        cwd=proyecto_con_workspaces.local_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert antes == despues


# --- La lista blanca se defiende sola ---------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ("fetch", "origin"),
        ("pull",),
        ("push", "origin", "main"),
        ("clone", "https://example.invalid/repo.git"),
        ("remote", "add", "otro", "https://example.invalid/x.git"),
        ("checkout", "main"),
        ("commit", "-m", "x"),
        ("merge", "main"),
        ("rebase", "main"),
        ("reset", "--hard"),
        ("clean", "-xdf"),
        ("worktree", "prune"),
        ("worktree", "move", "a", "b"),
        ("worktree", "lock"),
    ],
)
def test_comandos_fuera_de_la_lista_blanca_se_rechazan(
    workspace_git: LocalWorkspaceGit, tmp_path: Path, argv: tuple[str, ...]
) -> None:
    with pytest.raises(GitCommandNotAllowedError):
        workspace_git._run(tmp_path, *argv)


@pytest.mark.parametrize(
    "argv",
    [
        ("worktree", "remove", "--force", "/ruta"),
        ("worktree", "remove", "/ruta", "--force"),
        ("worktree", "add", "-f", "/ruta"),
    ],
)
def test_force_se_rechaza_en_cualquier_posicion(
    workspace_git: LocalWorkspaceGit, tmp_path: Path, argv: tuple[str, ...]
) -> None:
    """El descarte de cambios está fuera de alcance: no debe ser ni expresable."""
    with pytest.raises(GitCommandNotAllowedError):
        workspace_git._run(tmp_path, *argv)


def test_la_lista_blanca_no_contiene_comandos_de_escritura_inesperados() -> None:
    permitidos = {forma[0] for forma in ALLOWED_COMMANDS}
    assert permitidos == {"worktree", "rev-parse", "status", "branch"}
    assert not permitidos & COMANDOS_DE_RED


def test_el_inspector_de_solo_lectura_sigue_sin_poder_escribir() -> None:
    """No se ha ampliado la lista blanca del inspector para colar worktree."""
    from app.infrastructure.git.local_repository_inspector import ALLOWED_SUBCOMMANDS

    assert "worktree" not in ALLOWED_SUBCOMMANDS
    assert frozenset({"rev-parse", "branch", "status", "remote", "rev-list"}) == ALLOWED_SUBCOMMANDS


def test_un_fallo_de_git_no_expone_su_stderr(
    workspace_git: LocalWorkspaceGit, tmp_path: Path
) -> None:
    """El 409 lleva un mensaje nuestro; el stderr se queda en el log."""
    with pytest.raises(ConflictError) as error:
        workspace_git.remove_worktree(tmp_path, tmp_path / "no-existe")

    assert str(tmp_path) not in str(error.value)
    assert "fatal" not in str(error.value).lower()
