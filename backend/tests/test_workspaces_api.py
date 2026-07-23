"""API de workspaces: permisos, códigos de estado y qué NO se expone.

Los adaptadores de git y de registro se sustituyen por dobles en memoria: aquí
se comprueba el contrato HTTP, no Git. La integración real con Git está en
tests/test_workspace_manager.py, contra repositorios temporales.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_project_catalog, get_workspace_git, get_workspace_registry
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.role import Role
from app.domain.entities.workspace import (
    WorkingTreeState,
    WorkspaceId,
    WorkspaceRecord,
    WorktreeEntry,
)
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.workspace_git import WorkspaceGit
from app.domain.ports.workspace_registry import WorkspaceRegistry
from app.main import create_app
from tests.conftest import REPOSITORIO_DE_PRUEBA

RAMA = "ai/feat/algo"
RAIZ = Path("/opt/cmg-ai-factory")


class GitFalso(WorkspaceGit):
    """Doble en memoria. No ejecuta git ni toca el disco."""

    def __init__(self) -> None:
        self.worktrees: list[WorktreeEntry] = [
            WorktreeEntry(path=RAIZ / "projects" / "erp", branch="main", is_main=True)
        ]
        self.ramas = {"main"}
        self.estados: dict[Path, WorkingTreeState] = {}
        self.limpio = WorkingTreeState(is_clean=True, has_untracked=False)
        self.eliminados: list[Path] = []

    def list_worktrees(self, repository: Path) -> tuple[WorktreeEntry, ...]:
        return tuple(self.worktrees)

    def path_is_free(self, path: Path) -> bool:
        return all(entrada.path != path for entrada in self.worktrees)

    def worktree_exists(self, path: Path) -> bool:
        return any(entrada.path == path for entrada in self.worktrees)

    def branch_exists(self, repository: Path, branch: str) -> bool:
        return branch in self.ramas

    def working_tree_state(self, path: Path) -> WorkingTreeState | None:
        return self.estados.get(path, self.limpio)

    def add_worktree(self, repository: Path, path: Path, branch: str, base: str) -> None:
        self.ramas.add(branch)
        self.worktrees.append(WorktreeEntry(path=path, branch=branch, is_main=False))

    def remove_worktree(self, repository: Path, path: Path) -> None:
        self.worktrees = [e for e in self.worktrees if e.path != path]
        self.eliminados.append(path)


class RegistroFalso(WorkspaceRegistry):
    def __init__(self) -> None:
        self.registros: dict[str, WorkspaceRecord] = {}

    def save(self, record: WorkspaceRecord) -> None:
        self.registros[record.workspace_id.value] = record

    def get(self, workspace_id: WorkspaceId) -> WorkspaceRecord | None:
        return self.registros.get(workspace_id.value)

    def list_all(self) -> tuple[WorkspaceRecord, ...]:
        return tuple(self.registros.values())

    def delete(self, workspace_id: WorkspaceId) -> None:
        self.registros.pop(workspace_id.value, None)


class CatalogoFalso(ProjectCatalog):
    def __init__(self, project: ProjectMetadata) -> None:
        self._project = project

    def list_all(self) -> tuple[ProjectMetadata, ...]:
        return (self._project,)

    def get(self, key: ProjectKey) -> ProjectMetadata | None:
        return self._project if key == self._project.key else None


@pytest.fixture
def proyecto() -> ProjectMetadata:
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="ERP de prueba",
        local_path=RAIZ / "projects" / "erp",
        workspace_path=RAIZ / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        capabilities=ProjectCapabilities(frozenset({Capability.READ, Capability.CREATE_WORKSPACE})),
    )


@pytest.fixture
def git_falso() -> GitFalso:
    return GitFalso()


@pytest.fixture
def registro_falso() -> RegistroFalso:
    return RegistroFalso()


def _cliente(
    role: Role,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    git_falso: GitFalso,
    registro_falso: RegistroFalso,
) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_project_catalog] = lambda: CatalogoFalso(proyecto)
    app.dependency_overrides[get_workspace_git] = lambda: git_falso
    app.dependency_overrides[get_workspace_registry] = lambda: registro_falso
    with TestClient(app) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


@pytest.fixture
def admin(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    git_falso: GitFalso,
    registro_falso: RegistroFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.ADMIN, api_keys, proyecto, git_falso, registro_falso)


@pytest.fixture
def operator(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    git_falso: GitFalso,
    registro_falso: RegistroFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.OPERATOR, api_keys, proyecto, git_falso, registro_falso)


@pytest.fixture
def viewer(
    auth_env: None,
    api_keys: dict[Role, str],
    proyecto: ProjectMetadata,
    git_falso: GitFalso,
    registro_falso: RegistroFalso,
) -> Iterator[TestClient]:
    yield from _cliente(Role.VIEWER, api_keys, proyecto, git_falso, registro_falso)


def _crear(client: TestClient, rama: str = RAMA) -> dict:
    respuesta = client.post("/api/v1/workspaces", json={"project_key": "erp", "branch": rama})
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()


# --- Autenticación y autorización -------------------------------------------


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/workspaces"),
        ("GET", "/api/v1/workspaces/erp--x--000000000000"),
        ("POST", "/api/v1/workspaces"),
        ("DELETE", "/api/v1/workspaces/erp--x--000000000000"),
    ],
)
def test_sin_credencial_401(anonymous_client: TestClient, metodo: str, ruta: str) -> None:
    assert anonymous_client.request(metodo, ruta, json={}).status_code == 401


def test_viewer_no_puede_listar(viewer: TestClient) -> None:
    assert viewer.get("/api/v1/workspaces").status_code == 403


def test_viewer_no_puede_consultar(viewer: TestClient) -> None:
    assert viewer.get("/api/v1/workspaces/erp--x--000000000000").status_code == 403


def test_viewer_no_puede_crear(viewer: TestClient) -> None:
    respuesta = viewer.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
    assert respuesta.status_code == 403


def test_operator_puede_listar(operator: TestClient) -> None:
    assert operator.get("/api/v1/workspaces").status_code == 200


def test_operator_no_puede_crear(operator: TestClient) -> None:
    respuesta = operator.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
    assert respuesta.status_code == 403


def test_operator_no_puede_eliminar(operator: TestClient, admin: TestClient) -> None:
    creado = _crear(admin)
    respuesta = operator.delete(f"/api/v1/workspaces/{creado['workspace_id']}")
    assert respuesta.status_code == 403


# --- Operaciones ------------------------------------------------------------


def test_admin_crea_workspace(admin: TestClient) -> None:
    cuerpo = _crear(admin)

    assert cuerpo["project_key"] == "erp"
    assert cuerpo["branch"] == RAMA
    assert cuerpo["base_branch"] == "main"
    assert cuerpo["clean"] is True
    assert cuerpo["exists"] is True


def test_la_autoria_sale_de_la_credencial_no_del_cuerpo(admin: TestClient) -> None:
    """Nadie puede atribuir un workspace a otra persona."""
    respuesta = admin.post(
        "/api/v1/workspaces",
        json={"project_key": "erp", "branch": RAMA, "created_by": "otra-persona"},
    )
    assert respuesta.status_code == 201
    assert respuesta.json()["created_by"] == "test-admin"


def test_listar_y_consultar(admin: TestClient) -> None:
    creado = _crear(admin)

    listado = admin.get("/api/v1/workspaces").json()
    assert [w["workspace_id"] for w in listado["workspaces"]] == [creado["workspace_id"]]

    detalle = admin.get(f"/api/v1/workspaces/{creado['workspace_id']}").json()
    assert detalle["branch"] == RAMA


def test_eliminar_devuelve_204(admin: TestClient, git_falso: GitFalso) -> None:
    creado = _crear(admin)

    respuesta = admin.delete(f"/api/v1/workspaces/{creado['workspace_id']}")

    assert respuesta.status_code == 204
    assert len(git_falso.eliminados) == 1
    # La rama se conserva.
    assert RAMA in git_falso.ramas


def test_eliminar_dos_veces_da_404(admin: TestClient) -> None:
    creado = _crear(admin)
    admin.delete(f"/api/v1/workspaces/{creado['workspace_id']}")

    assert admin.delete(f"/api/v1/workspaces/{creado['workspace_id']}").status_code == 404


# --- Conflictos (409) -------------------------------------------------------


def test_workspace_duplicado_da_409(admin: TestClient) -> None:
    _crear(admin)
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
    assert respuesta.status_code == 409


def test_rama_existente_da_409(admin: TestClient, git_falso: GitFalso) -> None:
    git_falso.ramas.add(RAMA)
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
    assert respuesta.status_code == 409


def test_origen_sucio_da_409(
    admin: TestClient, git_falso: GitFalso, proyecto: ProjectMetadata
) -> None:
    """Sucio y sin rutas enumeradas: estado desconocido, bloquea como siempre."""
    git_falso.estados[proyecto.local_path] = WorkingTreeState(is_clean=False, has_untracked=False)
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
    assert respuesta.status_code == 409


def test_la_deriva_de_los_agent_yaml_del_equipo_no_bloquea(
    admin: TestClient, git_falso: GitFalso, proyecto: ProjectMetadata
) -> None:
    """La interfaz de equipo reescribe agents/*/agent.yaml sin confirmar (ADR 0018)."""
    git_falso.estados[proyecto.local_path] = WorkingTreeState(
        is_clean=False,
        has_untracked=False,
        dirty_paths=("agents/cto/agent.yaml",),
    )
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
    assert respuesta.status_code == 201, respuesta.text


def test_el_origen_sucio_nombra_los_ficheros_bloqueantes(
    admin: TestClient, git_falso: GitFalso, proyecto: ProjectMetadata
) -> None:
    """El 409 dice qué bloquea (rutas relativas) y no culpa a la deriva tolerada."""
    git_falso.estados[proyecto.local_path] = WorkingTreeState(
        is_clean=False,
        has_untracked=False,
        dirty_paths=("agents/cto/agent.yaml", "backend/app/main.py"),
    )
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})

    assert respuesta.status_code == 409
    detalle = respuesta.json()["detail"]
    assert "backend/app/main.py" in detalle
    assert "agents/cto/agent.yaml" not in detalle
    assert "/opt/" not in detalle


def test_workspace_con_cambios_no_se_elimina(admin: TestClient, git_falso: GitFalso) -> None:
    creado = _crear(admin)
    ruta = git_falso.worktrees[-1].path
    git_falso.estados[ruta] = WorkingTreeState(is_clean=False, has_untracked=False)

    respuesta = admin.delete(f"/api/v1/workspaces/{creado['workspace_id']}")

    assert respuesta.status_code == 409
    assert not git_falso.eliminados


def test_workspace_con_ficheros_sin_seguimiento_no_se_elimina(
    admin: TestClient, git_falso: GitFalso
) -> None:
    creado = _crear(admin)
    ruta = git_falso.worktrees[-1].path
    git_falso.estados[ruta] = WorkingTreeState(is_clean=False, has_untracked=True)

    respuesta = admin.delete(f"/api/v1/workspaces/{creado['workspace_id']}")

    assert respuesta.status_code == 409
    assert "sin seguimiento" in respuesta.json()["detail"]


def test_el_409_no_expone_stderr_ni_rutas(admin: TestClient, git_falso: GitFalso) -> None:
    git_falso.ramas.add(RAMA)
    detalle = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA}).json()[
        "detail"
    ]

    assert "/opt/" not in detalle
    assert "fatal" not in detalle.lower()


# --- Validación (422 / 404) -------------------------------------------------


@pytest.mark.parametrize("rama", ["main", "feature/algo", "ai/feat/con espacio", "ai/.."])
def test_rama_invalida_da_422(admin: TestClient, rama: str) -> None:
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "erp", "branch": rama})
    assert respuesta.status_code == 422


def test_proyecto_desconocido_da_422_por_enum(admin: TestClient) -> None:
    respuesta = admin.post("/api/v1/workspaces", json={"project_key": "marketing", "branch": RAMA})
    assert respuesta.status_code == 422


def test_proyecto_sin_capacidad_da_422(
    auth_env: None,
    api_keys: dict[Role, str],
    git_falso: GitFalso,
    registro_falso: RegistroFalso,
) -> None:
    sin_capacidad = ProjectMetadata(
        key=ProjectKey.ERP,
        name="ERP sin workspaces",
        local_path=RAIZ / "projects" / "erp",
        workspace_path=RAIZ / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        capabilities=ProjectCapabilities(frozenset({Capability.READ})),
    )
    for client in _cliente(Role.ADMIN, api_keys, sin_capacidad, git_falso, registro_falso):
        respuesta = client.post("/api/v1/workspaces", json={"project_key": "erp", "branch": RAMA})
        assert respuesta.status_code == 422
        assert "create_workspace" in respuesta.json()["detail"]


@pytest.mark.parametrize("identificador", ["no-existe", "erp--x--000000000000", "..%2Fescape"])
def test_workspace_inexistente_da_404(admin: TestClient, identificador: str) -> None:
    assert admin.get(f"/api/v1/workspaces/{identificador}").status_code == 404


# --- La API no expone rutas -------------------------------------------------


def test_ninguna_respuesta_expone_rutas_absolutas(admin: TestClient) -> None:
    """ADR 0006: ni local_path, ni workspace_path, ni la ruta del worktree."""
    creado = _crear(admin)

    cuerpos = [
        json.dumps(creado),
        admin.get("/api/v1/workspaces").text,
        admin.get(f"/api/v1/workspaces/{creado['workspace_id']}").text,
    ]

    for cuerpo in cuerpos:
        assert "/opt/cmg-ai-factory" not in cuerpo
        assert "workspace_path" not in cuerpo
        assert "local_path" not in cuerpo
        assert REPOSITORIO_DE_PRUEBA not in cuerpo


def test_el_schema_de_respuesta_no_declara_campo_de_ruta() -> None:
    from app.api.v1.schemas import WorkspaceResponse

    assert "path" not in WorkspaceResponse.model_fields


# --- Registro huérfano ------------------------------------------------------


def test_registro_huerfano_se_reporta_con_warning(
    admin: TestClient, git_falso: GitFalso, registro_falso: RegistroFalso, proyecto: ProjectMetadata
) -> None:
    registro_falso.save(
        WorkspaceRecord(
            workspace_id=WorkspaceId("erp--huerfano--000000000000"),
            project_key=ProjectKey.ERP,
            branch=AiBranch("ai/feat/huerfano"),
            base_branch="main",
            path=proyecto.workspace_path / "erp--huerfano--000000000000",
            created_at=datetime.now(UTC),
            created_by="test-admin",
        )
    )

    cuerpo = admin.get("/api/v1/workspaces/erp--huerfano--000000000000").json()

    assert cuerpo["exists"] is False
    assert cuerpo["clean"] is None
    assert any("huérfano" in w for w in cuerpo["warnings"])
