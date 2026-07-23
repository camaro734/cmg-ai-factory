"""Tests de la traducción de excepciones a respuestas HTTP.

Lo que se comprueba, además de los códigos, es que no se filtre nada interno.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.domain.entities.execution_plan import RiskLevel
from app.domain.services import planning_rules
from app.domain.services.planning_rules import Assessment

ENDPOINT = "/api/v1/orchestrator/plan"
SECRETO_INTERNO = "detalle-interno-que-no-debe-salir"


# --- 422 por entrada inválida ---------------------------------------------


@pytest.mark.parametrize("description", ["", "   ", "\n\t  "])
def test_descripcion_vacia_o_solo_espacios_devuelve_422(
    operator_client: TestClient, description: str
) -> None:
    response = operator_client.post(ENDPOINT, json={"description": description})

    assert response.status_code == 422


@pytest.mark.parametrize("project_hint", ["produccion", "erp-real", "", "FACTORY"])
def test_proyecto_invalido_devuelve_422(operator_client: TestClient, project_hint: str) -> None:
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Corregir una errata", "project_hint": project_hint},
    )

    assert response.status_code == 422


# --- 422 por invariante de dominio ----------------------------------------


def test_violacion_de_invariante_de_execution_plan_no_produce_500(
    raw_operator_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un plan imposible es un 422, no un 500.

    Se fuerza un dictamen incoherente —bloqueado pero sin condición de
    desbloqueo— que ExecutionPlan debe rechazar.
    """

    def _dictamen_incoherente(
        description: str,
        project_hint: object = None,
        *,
        unblocked: bool = False,
        visual_override: bool | None = None,
        research_override: bool | None = None,
    ) -> Assessment:
        return Assessment(
            project=planning_rules.ProjectKey.FACTORY,
            agent=planning_rules.AgentRole.SECURITY,
            provider="anthropic",
            model="claude-opus-4-8",
            risk=RiskLevel.BLOCKED,
            rationale=("dictamen de prueba",),
            unblock_condition=None,
        )

    monkeypatch.setattr(planning_rules, "assess", _dictamen_incoherente)

    response = raw_operator_client.post(ENDPOINT, json={"description": "Corregir una errata"})

    assert response.status_code == 422
    assert response.json()["detail"]


def test_el_mensaje_de_invariante_describe_la_regla_sin_filtrar_estado(
    raw_operator_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _sin_justificacion(
        description: str,
        project_hint: object = None,
        *,
        unblocked: bool = False,
        visual_override: bool | None = None,
        research_override: bool | None = None,
    ) -> Assessment:
        return Assessment(
            project=planning_rules.ProjectKey.FACTORY,
            agent=planning_rules.AgentRole.DEVELOPER,
            provider="anthropic",
            model="claude-sonnet-5",
            risk=RiskLevel.LOW,
            rationale=(),
            unblock_condition=None,
        )

    monkeypatch.setattr(planning_rules, "assess", _sin_justificacion)

    response = raw_operator_client.post(ENDPOINT, json={"description": "Corregir una errata"})

    assert response.status_code == 422
    assert "Traceback" not in response.text
    assert "app/" not in response.text


# --- 500 genérico ----------------------------------------------------------


def test_excepcion_inesperada_devuelve_500_generico_sin_detalles(
    raw_operator_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _revienta(self: PlanWorkRequest, request: object) -> None:
        raise RuntimeError(SECRETO_INTERNO)

    monkeypatch.setattr(PlanWorkRequest, "execute", _revienta)

    response = raw_operator_client.post(ENDPOINT, json={"description": "Corregir una errata"})

    assert response.status_code == 500
    assert SECRETO_INTERNO not in response.text
    assert "Traceback" not in response.text
    assert "RuntimeError" not in response.text
    assert response.json() == {"detail": "Error interno del servidor."}


def test_error_de_plataforma_no_expone_su_mensaje(
    raw_operator_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ConfigurationError puede contener rutas: el mensaje no debe salir."""
    from app.core.exceptions import ConfigurationError

    def _revienta(self: PlanWorkRequest, request: object) -> None:
        raise ConfigurationError(SECRETO_INTERNO)

    monkeypatch.setattr(PlanWorkRequest, "execute", _revienta)

    response = raw_operator_client.post(ENDPOINT, json={"description": "Corregir una errata"})

    assert response.status_code == 500
    assert SECRETO_INTERNO not in response.text
    assert response.json() == {"detail": "Error interno del servidor."}


# --- Los caminos correctos siguen funcionando ------------------------------


def test_las_peticiones_validas_siguen_respondiendo_200(operator_client: TestClient) -> None:
    response = operator_client.post(
        ENDPOINT,
        json={"description": "Añadir un endpoint de estado al backend de la plataforma"},
    )

    assert response.status_code == 200
