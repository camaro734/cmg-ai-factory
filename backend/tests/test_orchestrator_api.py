"""Tests del endpoint POST /api/v1/orchestrator/plan."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

ENDPOINT = "/api/v1/orchestrator/plan"


def test_planifica_una_tarea_rutinaria(operator_client: TestClient) -> None:
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Añadir un endpoint de estado al backend de la plataforma"},
    )

    assert response.status_code == 200
    plan = response.json()
    assert plan["risk"] == "low"
    assert plan["requires_human_approval"] is False
    assert plan["project"] == "factory"
    assert plan["steps"]
    assert plan["rationale"]
    assert plan["unblock_condition"] is None


def test_una_tarea_bloqueada_devuelve_200_con_el_plan(operator_client: TestClient) -> None:
    """El bloqueo es un resultado del análisis, no un error de la petición."""
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Eliminar datos de producción de la base de datos"},
    )

    assert response.status_code == 200
    plan = response.json()
    assert plan["risk"] == "blocked"
    assert plan["requires_human_approval"] is True
    assert plan["steps"] == []
    assert plan["unblock_condition"]
    assert plan["agent"] == "security"


def test_el_project_hint_tiene_prioridad(operator_client: TestClient) -> None:
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Corregir una errata", "project_hint": "telemetry"},
    )

    assert response.status_code == 200
    assert response.json()["project"] == "telemetry"


def test_conserva_el_identificador_de_la_peticion(operator_client: TestClient) -> None:
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Corregir una errata", "request_id": "wr-123"},
    )

    assert response.json()["work_request_id"] == "wr-123"


def test_genera_identificador_si_no_se_indica(operator_client: TestClient) -> None:
    response = operator_client.post(ENDPOINT, json={"description": "Corregir una errata"})

    assert response.json()["work_request_id"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"description": ""},
        {"description": "   ", "project_hint": "erp"},
        {"description": "Corregir una errata", "project_hint": "produccion"},
    ],
)
def test_peticiones_invalidas_son_rechazadas(
    operator_client: TestClient, payload: dict[str, str]
) -> None:
    response = operator_client.post(ENDPOINT, json=payload)

    assert response.status_code == 422


def test_el_plan_sigue_el_flujo_obligatorio(operator_client: TestClient) -> None:
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Añadir un endpoint de estado al backend de la plataforma"},
    )

    steps = " ".join(step["description"].lower() for step in response.json()["steps"])
    assert "ai/" in steps
    assert "worktree" in steps
    assert "preflight" in steps
    assert "pull request" in steps
    assert "aprobación humana" in steps


def test_todos_los_proyectos_del_enum_estan_en_el_catalogo(operator_client: TestClient) -> None:
    """El catálogo config/projects.yaml es la única fuente de verdad."""
    from app.domain.entities.execution_plan import ProjectKey

    catalogued = {p["key"] for p in operator_client.get("/api/v1/projects").json()["projects"]}

    assert {p.value for p in ProjectKey} <= catalogued
