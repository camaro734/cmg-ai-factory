"""Tests de los endpoints de dashboard por proyecto.

Cubre los tres endpoints: /projects/{key}/pulls, /projects/{key}/checks
y /projects/{key}/activity. Los registros se inyectan con mocks para no
depender de que existan ficheros ni repositorios.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

BASE = "/api/v1/projects"
TS = datetime(2024, 6, 1, 12, 0, 0, tzinfo=UTC)


def _mock_pr(number: int = 7, project_key: str = "factory", execution_id: str = "exec-1") -> object:
    """Objeto que imita lo que devolvería PipelineRegistry.list_all()."""
    pr = SimpleNamespace(
        number=number,
        url=f"https://github.com/test/repo/pull/{number}",
        title=f"feat: PR #{number}",
        branch=f"ai/task/{execution_id}",
    )
    return SimpleNamespace(
        project_key=project_key,
        execution_id=execution_id,
        pull_request=pr,
        finished_at=TS,
        updated_at=TS,
        status=SimpleNamespace(value="awaiting_approval"),
        verifications=(),
    )


def _mock_pipeline(
    project_key: str = "factory",
    execution_id: str = "exec-1",
    verifications: tuple = (),
    updated_at: datetime = TS,
    pull_request=None,
) -> object:
    return SimpleNamespace(
        project_key=project_key,
        execution_id=execution_id,
        pull_request=pull_request,
        finished_at=TS,
        updated_at=updated_at,
        status=SimpleNamespace(value="awaiting_approval"),
        verifications=verifications,
    )


def _mock_execution(project_key: str = "factory", execution_id: str = "exec-1") -> object:
    record = MagicMock()
    record.project_key = project_key
    record.execution_id = SimpleNamespace(value=execution_id)
    record.branch = SimpleNamespace(value="ai/task/x")
    record.status = SimpleNamespace(value="succeeded")
    record.created_at = TS
    record.updated_at = TS
    return record


# --- /pulls ----------------------------------------------------------------


def test_pulls_requiere_autenticacion(anonymous_client: TestClient) -> None:
    assert anonymous_client.get(f"{BASE}/factory/pulls").status_code == 401


def test_pulls_requiere_permiso_de_operador(viewer_client: TestClient) -> None:
    assert viewer_client.get(f"{BASE}/factory/pulls").status_code == 403


def test_pulls_proyecto_inexistente_devuelve_404(operator_client: TestClient) -> None:
    assert operator_client.get(f"{BASE}/marketing/pulls").status_code == 404


def test_pulls_sin_pipelines_devuelve_lista_vacia(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = MagicMock()
    registry.list_all.return_value = ()
    monkeypatch.setattr(operator_client.app.state, "pipeline_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/pulls")

    assert resp.status_code == 200
    assert resp.json()["pull_requests"] == []


def test_pulls_devuelve_prs_del_proyecto(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pipelines = [
        _mock_pr(number=7, project_key="factory", execution_id="exec-1"),
        _mock_pr(number=42, project_key="erp", execution_id="exec-2"),
        _mock_pipeline(project_key="factory", execution_id="exec-3"),
    ]
    registry = MagicMock()
    registry.list_all.return_value = pipelines
    monkeypatch.setattr(operator_client.app.state, "pipeline_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/pulls")

    assert resp.status_code == 200
    prs = resp.json()["pull_requests"]
    assert len(prs) == 1
    assert prs[0]["number"] == 7
    assert prs[0]["title"] == "feat: PR #7"
    assert prs[0]["execution_id"] == "exec-1"


def test_pulls_no_incluye_prs_de_otros_proyectos(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = MagicMock()
    registry.list_all.return_value = [
        _mock_pr(number=1, project_key="erp", execution_id="exec-erp"),
    ]
    monkeypatch.setattr(operator_client.app.state, "pipeline_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/pulls")

    assert resp.status_code == 200
    assert resp.json()["pull_requests"] == []


# --- /checks ---------------------------------------------------------------


def test_checks_requiere_autenticacion(anonymous_client: TestClient) -> None:
    assert anonymous_client.get(f"{BASE}/factory/checks").status_code == 401


def test_checks_requiere_permiso_de_operador(viewer_client: TestClient) -> None:
    assert viewer_client.get(f"{BASE}/factory/checks").status_code == 403


def test_checks_proyecto_inexistente_devuelve_404(operator_client: TestClient) -> None:
    assert operator_client.get(f"{BASE}/marketing/checks").status_code == 404


def test_checks_sin_pipelines_devuelve_sin_datos(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = MagicMock()
    registry.list_all.return_value = ()
    monkeypatch.setattr(operator_client.app.state, "pipeline_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/checks")

    assert resp.status_code == 200
    body = resp.json()
    assert body["pipeline_execution_id"] is None
    assert body["verifications"] == []


def test_checks_devuelve_verificaciones_del_pipeline_mas_reciente(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v_old = SimpleNamespace(name="test", status="failed", exit_code=1)
    v_new = SimpleNamespace(name="test", status="succeeded", exit_code=0)
    dt_old = datetime(2024, 1, 1, tzinfo=UTC)
    dt_new = datetime(2024, 6, 1, tzinfo=UTC)
    pipelines = [
        _mock_pipeline("factory", "exec-old", verifications=(v_old,), updated_at=dt_old),
        _mock_pipeline("factory", "exec-new", verifications=(v_new,), updated_at=dt_new),
    ]
    registry = MagicMock()
    registry.list_all.return_value = pipelines
    monkeypatch.setattr(operator_client.app.state, "pipeline_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/checks")

    assert resp.status_code == 200
    body = resp.json()
    assert body["pipeline_execution_id"] == "exec-new"
    assert len(body["verifications"]) == 1
    assert body["verifications"][0]["name"] == "test"
    assert body["verifications"][0]["status"] == "succeeded"


def test_checks_no_mezcla_datos_de_otros_proyectos(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v_erp = SimpleNamespace(name="lint", status="failed", exit_code=2)
    registry = MagicMock()
    registry.list_all.return_value = [
        _mock_pipeline("erp", "exec-erp", verifications=(v_erp,)),
    ]
    monkeypatch.setattr(operator_client.app.state, "pipeline_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/checks")

    assert resp.status_code == 200
    assert resp.json()["pipeline_execution_id"] is None
    assert resp.json()["verifications"] == []


# --- /activity -------------------------------------------------------------


def test_activity_requiere_autenticacion(anonymous_client: TestClient) -> None:
    assert anonymous_client.get(f"{BASE}/factory/activity").status_code == 401


def test_activity_requiere_permiso_de_operador(viewer_client: TestClient) -> None:
    assert viewer_client.get(f"{BASE}/factory/activity").status_code == 403


def test_activity_proyecto_inexistente_devuelve_404(operator_client: TestClient) -> None:
    assert operator_client.get(f"{BASE}/marketing/activity").status_code == 404


def test_activity_sin_ejecuciones_devuelve_lista_vacia(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = MagicMock()
    registry.list_all.return_value = ()
    monkeypatch.setattr(operator_client.app.state, "execution_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/activity")

    assert resp.status_code == 200
    assert resp.json()["executions"] == []


def test_activity_devuelve_ejecuciones_del_proyecto(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _mock_execution("factory", "exec-factory"),
        _mock_execution("erp", "exec-erp"),
    ]
    registry = MagicMock()
    registry.list_all.return_value = records
    monkeypatch.setattr(operator_client.app.state, "execution_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/activity")

    assert resp.status_code == 200
    execs = resp.json()["executions"]
    assert len(execs) == 1
    assert execs[0]["execution_id"] == "exec-factory"
    assert execs[0]["branch"] == "ai/task/x"


def test_activity_limita_a_veinte_ejecuciones(
    operator_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [_mock_execution("factory", f"exec-{i}") for i in range(30)]
    registry = MagicMock()
    registry.list_all.return_value = records
    monkeypatch.setattr(operator_client.app.state, "execution_registry", registry)

    resp = operator_client.get(f"{BASE}/factory/activity")

    assert resp.status_code == 200
    assert len(resp.json()["executions"]) == 20
