"""Workspace Manager sobre repositorios Git temporales.

Nada de esto toca /opt/cmg-ai-factory: cada test se crea su repositorio en
tmp_path. Tampoco hay red: ver tests/test_workspace_no_network.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.application.use_cases.workspace_commands import CreateWorkspace, RemoveWorkspace
from app.application.use_cases.workspace_queries import (
    ORPHAN_WARNING,
    UNTRACKED_WARNING,
    GetWorkspace,
    ListWorkspaces,
)
from app.core.exceptions import ConflictError, NotFoundError
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.exceptions import DomainValidationError
from app.infrastructure.git.local_workspace_git import LocalWorkspaceGit
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry
from tests.conftest import git

RAMA = "ai/feat/algo"

# --- Creación ---------------------------------------------------------------


def test_crear_workspace(
    crear_workspace: CreateWorkspace, proyecto_con_workspaces: ProjectMetadata
) -> None:
    workspace = crear_workspace.execute("erp", RAMA, created_by="test-admin")

    assert workspace.exists
    assert workspace.clean is True
    assert workspace.record.branch.value == RAMA
    assert workspace.record.base_branch == "main"
    assert workspace.record.created_by == "test-admin"
    assert workspace.record.path.is_dir()
    assert (workspace.record.path / "README.md").is_file()


def test_el_workspace_queda_dentro_del_area(
    crear_workspace: CreateWorkspace, proyecto_con_workspaces: ProjectMetadata
) -> None:
    workspace = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    assert workspace.record.path.parent == proyecto_con_workspaces.workspace_path


def test_el_workspace_esta_en_su_propia_rama(
    crear_workspace: CreateWorkspace, workspace_git: LocalWorkspaceGit
) -> None:
    workspace = crear_workspace.execute("erp", RAMA, created_by="test-admin")

    entradas = workspace_git.list_worktrees(workspace.record.path)
    rama_del_workspace = {
        e.branch for e in entradas if e.path.resolve() == workspace.record.path.resolve()
    }
    assert rama_del_workspace == {RAMA}


def test_el_repositorio_principal_sigue_en_main_y_limpio(
    crear_workspace: CreateWorkspace,
    proyecto_con_workspaces: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
) -> None:
    """Invariante aprobada: se escriben metadatos, no el árbol de trabajo."""
    principal = proyecto_con_workspaces.local_path
    antes = sorted(p.name for p in principal.iterdir() if p.name != ".git")

    crear_workspace.execute("erp", RAMA, created_by="test-admin")

    entradas = workspace_git.list_worktrees(principal)
    assert entradas[0].is_main
    assert entradas[0].branch == "main"
    assert workspace_git.working_tree_state(principal) is not None
    assert workspace_git.working_tree_state(principal).is_clean  # type: ignore[union-attr]
    assert sorted(p.name for p in principal.iterdir() if p.name != ".git") == antes


def test_no_se_crea_si_el_origen_esta_sucio(
    crear_workspace: CreateWorkspace, proyecto_con_workspaces: ProjectMetadata
) -> None:
    (proyecto_con_workspaces.local_path / "pendiente.txt").write_text("x", encoding="utf-8")

    with pytest.raises(ConflictError, match="cambios sin confirmar"):
        crear_workspace.execute("erp", RAMA, created_by="test-admin")

    assert not proyecto_con_workspaces.workspace_path.exists()


def test_el_409_de_origen_sucio_nombra_el_fichero(
    crear_workspace: CreateWorkspace, proyecto_con_workspaces: ProjectMetadata
) -> None:
    (proyecto_con_workspaces.local_path / "pendiente.txt").write_text("x", encoding="utf-8")

    with pytest.raises(ConflictError, match="pendiente.txt"):
        crear_workspace.execute("erp", RAMA, created_by="test-admin")


def test_la_deriva_de_un_agent_yaml_del_equipo_no_bloquea(
    crear_workspace: CreateWorkspace,
    proyecto_con_workspaces: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
) -> None:
    """Con git real: un agent.yaml reescrito por la interfaz de equipo (ADR 0018)
    deja el origen sucio, pero el workspace se crea desde el estado confirmado."""
    origen = proyecto_con_workspaces.local_path
    yaml_de_rol = origen / "agents" / "cto" / "agent.yaml"
    yaml_de_rol.parent.mkdir(parents=True)
    yaml_de_rol.write_text("provider: anthropic\nmodel: claude-opus-4-8\n", encoding="utf-8")
    git(origen, "add", "agents/cto/agent.yaml")
    git(origen, "commit", "-q", "-m", "agente cto")

    yaml_de_rol.write_text("provider: openai\nmodel: gpt-5.5-pro\n", encoding="utf-8")

    estado = workspace_git.working_tree_state(origen)
    assert estado is not None
    assert estado.is_clean is False
    assert estado.dirty_paths == ("agents/cto/agent.yaml",)

    workspace = crear_workspace.execute("erp", RAMA, created_by="test-admin")

    assert workspace.exists
    # El worktree nace del estado confirmado: no arrastra la deriva.
    contenido = (workspace.record.path / "agents" / "cto" / "agent.yaml").read_text(
        encoding="utf-8"
    )
    assert "anthropic" in contenido


def test_no_se_crea_sobre_rama_que_ya_existe(
    crear_workspace: CreateWorkspace, proyecto_con_workspaces: ProjectMetadata
) -> None:
    git(proyecto_con_workspaces.local_path, "branch", RAMA)

    with pytest.raises(ConflictError, match="ya existe"):
        crear_workspace.execute("erp", RAMA, created_by="test-admin")


def test_no_se_crea_dos_veces_el_mismo_workspace(crear_workspace: CreateWorkspace) -> None:
    crear_workspace.execute("erp", RAMA, created_by="test-admin")

    with pytest.raises(ConflictError):
        crear_workspace.execute("erp", RAMA, created_by="test-admin")


@pytest.mark.parametrize("rama", ["main", "feature/algo", "ai/feat/con espacio", "ai/.."])
def test_no_se_crea_con_rama_invalida(crear_workspace: CreateWorkspace, rama: str) -> None:
    with pytest.raises(DomainValidationError):
        crear_workspace.execute("erp", rama, created_by="test-admin")


def test_no_se_crea_si_la_rama_base_no_existe(
    crear_workspace: CreateWorkspace,
    proyecto_con_workspaces: ProjectMetadata,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin la rama base en local NO se sale a la red a buscarla."""
    monkeypatch.setattr(
        LocalWorkspaceGit,
        "branch_exists",
        lambda self, repository, branch: False,
    )

    with pytest.raises(DomainValidationError, match="no existe localmente"):
        crear_workspace.execute("erp", RAMA, created_by="test-admin")


def test_no_se_crea_sin_la_capacidad_create_workspace(
    proyecto_con_workspaces: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
    from tests.conftest import CatalogoDeUnProyecto

    sin_capacidad = replace(
        proyecto_con_workspaces,
        capabilities=ProjectCapabilities(frozenset({Capability.READ})),
    )
    caso = CreateWorkspace(CatalogoDeUnProyecto(sin_capacidad), workspace_git, workspace_registry)

    with pytest.raises(DomainValidationError, match="create_workspace"):
        caso.execute("erp", RAMA, created_by="test-admin")


def test_proyecto_desconocido(crear_workspace: CreateWorkspace) -> None:
    with pytest.raises(NotFoundError):
        crear_workspace.execute("telemetry", RAMA, created_by="test-admin")


# --- Consulta ---------------------------------------------------------------


def test_listar_workspaces(
    crear_workspace: CreateWorkspace,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    crear_workspace.execute("erp", "ai/feat/uno", created_by="test-admin")
    crear_workspace.execute("erp", "ai/feat/dos", created_by="test-admin")

    workspaces = ListWorkspaces(workspace_git, workspace_registry).execute()

    assert {w.record.branch.value for w in workspaces} == {"ai/feat/uno", "ai/feat/dos"}
    assert all(w.clean for w in workspaces)


def test_listado_vacio_sin_registro(
    workspace_git: LocalWorkspaceGit, workspace_registry: JsonWorkspaceRegistry
) -> None:
    assert ListWorkspaces(workspace_git, workspace_registry).execute() == ()


def test_consultar_workspace(
    crear_workspace: CreateWorkspace,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")

    obtenido = GetWorkspace(workspace_git, workspace_registry).execute(
        creado.record.workspace_id.value
    )
    assert obtenido.record.branch.value == RAMA
    assert obtenido.clean is True


def test_workspace_con_cambios_se_reporta_sucio(
    crear_workspace: CreateWorkspace,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    (creado.record.path / "README.md").write_text("modificado\n", encoding="utf-8")

    obtenido = GetWorkspace(workspace_git, workspace_registry).execute(
        creado.record.workspace_id.value
    )
    assert obtenido.clean is False


def test_workspace_con_ficheros_sin_seguimiento_avisa(
    crear_workspace: CreateWorkspace,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    (creado.record.path / "nuevo.txt").write_text("x", encoding="utf-8")

    obtenido = GetWorkspace(workspace_git, workspace_registry).execute(
        creado.record.workspace_id.value
    )
    assert UNTRACKED_WARNING in obtenido.warnings


def test_registro_huerfano_avisa_y_no_rompe(
    crear_workspace: CreateWorkspace,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    """JSON presente, worktree ausente: warning, no excepción, y no se limpia solo."""
    import shutil

    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    shutil.rmtree(creado.record.path)

    obtenido = GetWorkspace(workspace_git, workspace_registry).execute(
        creado.record.workspace_id.value
    )
    assert obtenido.exists is False
    assert obtenido.clean is None
    assert ORPHAN_WARNING in obtenido.warnings
    # v1 no borra registros huérfanos automáticamente.
    assert workspace_registry.get(creado.record.workspace_id) is not None


@pytest.mark.parametrize("identificador", ["no-existe", "../escape", "erp--x--000000000000"])
def test_consultar_workspace_inexistente(
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
    identificador: str,
) -> None:
    with pytest.raises(NotFoundError):
        GetWorkspace(workspace_git, workspace_registry).execute(identificador)


# --- Eliminación ------------------------------------------------------------


def test_eliminar_workspace_limpio(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")

    eliminar_workspace.execute(creado.record.workspace_id.value)

    assert not creado.record.path.exists()
    assert workspace_registry.get(creado.record.workspace_id) is None


def test_al_eliminar_se_conserva_la_rama(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    proyecto_con_workspaces: ProjectMetadata,
    workspace_git: LocalWorkspaceGit,
) -> None:
    """Decisión explícita: borrar la rama podría perder commits."""
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")

    eliminar_workspace.execute(creado.record.workspace_id.value)

    assert workspace_git.branch_exists(proyecto_con_workspaces.local_path, RAMA)


def test_no_se_elimina_un_workspace_con_cambios(
    crear_workspace: CreateWorkspace, eliminar_workspace: RemoveWorkspace
) -> None:
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    (creado.record.path / "README.md").write_text("modificado\n", encoding="utf-8")

    with pytest.raises(ConflictError, match="cambios sin confirmar"):
        eliminar_workspace.execute(creado.record.workspace_id.value)

    assert creado.record.path.is_dir()


def test_no_se_elimina_un_workspace_con_ficheros_sin_seguimiento(
    crear_workspace: CreateWorkspace, eliminar_workspace: RemoveWorkspace
) -> None:
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    (creado.record.path / "sin-seguir.txt").write_text("trabajo\n", encoding="utf-8")

    with pytest.raises(ConflictError, match="sin seguimiento"):
        eliminar_workspace.execute(creado.record.workspace_id.value)

    assert (creado.record.path / "sin-seguir.txt").is_file()


def test_no_se_elimina_un_workspace_no_gestionado(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    workspace_registry: JsonWorkspaceRegistry,
) -> None:
    """Sin registro de la fábrica no hay eliminación posible."""
    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    workspace_registry.delete(creado.record.workspace_id)

    with pytest.raises(NotFoundError):
        eliminar_workspace.execute(creado.record.workspace_id.value)

    assert creado.record.path.is_dir()


def test_no_se_elimina_si_el_registro_apunta_fuera_del_area(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    workspace_registry: JsonWorkspaceRegistry,
    tmp_path: Path,
) -> None:
    """Registro manipulado para apuntar a un directorio ajeno."""
    from dataclasses import replace

    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    ajeno = tmp_path / "directorio-ajeno"
    ajeno.mkdir()
    (ajeno / "importante.txt").write_text("no me borres\n", encoding="utf-8")

    workspace_registry.save(replace(creado.record, path=ajeno))

    with pytest.raises(ConflictError, match="fuera del área permitida"):
        eliminar_workspace.execute(creado.record.workspace_id.value)

    assert (ajeno / "importante.txt").is_file()


def test_no_se_elimina_el_worktree_principal(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    workspace_registry: JsonWorkspaceRegistry,
    proyecto_con_workspaces: ProjectMetadata,
) -> None:
    """Registro apuntando al repositorio principal: se rechaza por contención."""
    from dataclasses import replace

    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    workspace_registry.save(replace(creado.record, path=proyecto_con_workspaces.local_path))

    with pytest.raises(ConflictError):
        eliminar_workspace.execute(creado.record.workspace_id.value)

    assert (proyecto_con_workspaces.local_path / "README.md").is_file()


def test_no_se_elimina_un_directorio_que_no_es_worktree(
    crear_workspace: CreateWorkspace,
    eliminar_workspace: RemoveWorkspace,
    workspace_registry: JsonWorkspaceRegistry,
    proyecto_con_workspaces: ProjectMetadata,
) -> None:
    """Dentro del área, pero no registrado como worktree: tampoco se toca."""
    from dataclasses import replace

    creado = crear_workspace.execute("erp", RAMA, created_by="test-admin")
    intruso = proyecto_con_workspaces.workspace_path / "creado-a-mano"
    intruso.mkdir()
    (intruso / "datos.txt").write_text("ajeno\n", encoding="utf-8")

    workspace_registry.save(replace(creado.record, path=intruso))

    with pytest.raises(ConflictError, match="no figura como worktree"):
        eliminar_workspace.execute(creado.record.workspace_id.value)

    assert (intruso / "datos.txt").is_file()
