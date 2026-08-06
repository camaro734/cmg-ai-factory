"""Registro de workspaces en JSON. Sin base de datos (ADR 0007).

Todo en tmp_path: ningún test escribe en /opt/cmg-ai-factory/state.
"""

from __future__ import annotations

import json
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId, WorkspaceRecord
from app.infrastructure.state.json_records import DIRECTORY_MODE, FILE_MODE, MANAGED_BY
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry

ID = "erp--feat-algo--0123456789ab"


def _record(path: Path) -> WorkspaceRecord:
    return WorkspaceRecord(
        workspace_id=WorkspaceId(ID),
        project_key=ProjectKey.ERP,
        branch=AiBranch("ai/feat/algo"),
        base_branch="main",
        path=path,
        created_at=datetime(2026, 7, 19, 10, 0, tzinfo=UTC),
        created_by="test-admin",
    )


@pytest.fixture
def registro(tmp_path: Path) -> JsonWorkspaceRegistry:
    return JsonWorkspaceRegistry(tmp_path / "state" / "workspaces")


def test_construir_el_registro_no_toca_el_disco(tmp_path: Path) -> None:
    """Crear la aplicación no debe tener efectos en el sistema de ficheros."""
    raiz = tmp_path / "state" / "workspaces"
    JsonWorkspaceRegistry(raiz)
    assert not raiz.exists()


def test_guardar_y_recuperar(registro: JsonWorkspaceRegistry, tmp_path: Path) -> None:
    original = _record(tmp_path / "ws")
    registro.save(original)

    recuperado = registro.get(WorkspaceId(ID))

    assert recuperado == original


def test_listar(registro: JsonWorkspaceRegistry, tmp_path: Path) -> None:
    registro.save(_record(tmp_path / "ws"))
    assert len(registro.list_all()) == 1


def test_listar_sin_directorio_devuelve_vacio(registro: JsonWorkspaceRegistry) -> None:
    assert registro.list_all() == ()


def test_eliminar(registro: JsonWorkspaceRegistry, tmp_path: Path) -> None:
    registro.save(_record(tmp_path / "ws"))
    registro.delete(WorkspaceId(ID))

    assert registro.get(WorkspaceId(ID)) is None
    assert registro.list_all() == ()


def test_eliminar_lo_inexistente_no_falla(registro: JsonWorkspaceRegistry) -> None:
    registro.delete(WorkspaceId(ID))


def test_permisos_restrictivos(registro: JsonWorkspaceRegistry, tmp_path: Path) -> None:
    registro.save(_record(tmp_path / "ws"))

    directorio = tmp_path / "state" / "workspaces"
    fichero = directorio / f"{ID}.json"

    assert stat.S_IMODE(directorio.stat().st_mode) == DIRECTORY_MODE
    assert stat.S_IMODE(fichero.stat().st_mode) == FILE_MODE


def test_la_escritura_no_deja_temporales(registro: JsonWorkspaceRegistry, tmp_path: Path) -> None:
    registro.save(_record(tmp_path / "ws"))
    registro.save(_record(tmp_path / "ws"))

    ficheros = list((tmp_path / "state" / "workspaces").iterdir())
    assert [f.name for f in ficheros] == [f"{ID}.json"]


def test_el_registro_no_contiene_secretos(registro: JsonWorkspaceRegistry, tmp_path: Path) -> None:
    registro.save(_record(tmp_path / "ws"))
    datos = json.loads((tmp_path / "state" / "workspaces" / f"{ID}.json").read_text())

    assert set(datos) == {
        "managed_by",
        "version",
        "workspace_id",
        "project_key",
        "branch",
        "base_branch",
        "path",
        "created_at",
        "created_by",
    }
    assert datos["managed_by"] == MANAGED_BY


def test_un_registro_sin_la_marca_se_considera_ajeno(
    registro: JsonWorkspaceRegistry, tmp_path: Path
) -> None:
    """Sin `managed_by` no es nuestro, y lo que no es nuestro no se gestiona."""
    directorio = tmp_path / "state" / "workspaces"
    directorio.mkdir(parents=True)
    (directorio / f"{ID}.json").write_text(
        json.dumps({"workspace_id": ID, "project_key": "erp", "branch": "ai/feat/algo"}),
        encoding="utf-8",
    )

    assert registro.get(WorkspaceId(ID)) is None
    assert registro.list_all() == ()


def test_un_registro_ilegible_se_omite_sin_romper_el_listado(
    registro: JsonWorkspaceRegistry, tmp_path: Path
) -> None:
    registro.save(_record(tmp_path / "ws"))
    directorio = tmp_path / "state" / "workspaces"
    (directorio / "roto.json").write_text("{esto no es json", encoding="utf-8")

    assert len(registro.list_all()) == 1


def test_un_registro_con_campos_invalidos_se_omite(
    registro: JsonWorkspaceRegistry, tmp_path: Path
) -> None:
    directorio = tmp_path / "state" / "workspaces"
    directorio.mkdir(parents=True)
    (directorio / f"{ID}.json").write_text(
        json.dumps(
            {
                "managed_by": MANAGED_BY,
                "version": 1,
                "workspace_id": ID,
                "project_key": "erp",
                # Rama que viola la invariante ai/*.
                "branch": "main",
                "base_branch": "main",
                "path": "/tmp/x",
                "created_at": "2026-07-19T10:00:00+00:00",
                "created_by": "test",
            }
        ),
        encoding="utf-8",
    )

    assert registro.get(WorkspaceId(ID)) is None
