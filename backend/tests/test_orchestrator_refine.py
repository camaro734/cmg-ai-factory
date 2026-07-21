"""Tests del endpoint POST /api/v1/orchestrator/refine.

Cubre las tres salidas del análisis (sobre un refinador falso inyectado), la
degradación limpia a `unavailable` cuando el proveedor del CTO no está
configurado (el stub real del arranque), el permiso exigido y la validación de
entrada.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_refine_request
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.entities.role import Role
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.role_agent import (
    RefinementAnswer,
    RefinementKind,
    RefinementQuestion,
    RequestRefinement,
    RequestRefiner,
    RoleAgentContext,
    RoleAgentError,
)
from app.main import create_app

ENDPOINT = "/api/v1/orchestrator/refine"


class _CatalogoVacio(ProjectCatalog):
    def list_all(self) -> tuple[ProjectMetadata, ...]:
        return ()

    def get(self, key: ProjectKey) -> ProjectMetadata | None:
        return None


class _RefinerFalso(RequestRefiner):
    """Devuelve un refinamiento fijo, o lanza lo que se le indique."""

    def __init__(
        self, resultado: RequestRefinement | None = None, *, error: Exception | None = None
    ) -> None:
        self._resultado = resultado
        self._error = error
        self.last_answers: tuple[RefinementAnswer, ...] = ()

    async def refine(
        self,
        context: RoleAgentContext,
        *,
        previous_answers: tuple[RefinementAnswer, ...] = (),
        project_briefing: str | None = None,
    ) -> RequestRefinement:
        self.last_answers = previous_answers
        if self._error is not None:
            raise self._error
        assert self._resultado is not None
        return self._resultado


def _client_with_refiner(
    api_keys: dict[Role, str],
    refiner: RequestRefiner,
    *,
    role: Role = Role.OPERATOR,
    raise_server_exceptions: bool = True,
) -> Iterator[TestClient]:
    from app.application.use_cases.refine_request import RefineRequest

    app = create_app()
    app.dependency_overrides[get_refine_request] = lambda: RefineRequest(_CatalogoVacio(), refiner)
    with TestClient(app, raise_server_exceptions=raise_server_exceptions) as client:
        client.headers["X-API-Key"] = api_keys[role]
        yield client


# --- Las tres salidas del análisis (refinador inyectado) --------------------


def test_peticion_clara_devuelve_reformulacion(auth_env: None, api_keys: dict[Role, str]) -> None:
    refiner = _RefinerFalso(
        RequestRefinement(kind=RefinementKind.CLEAR, refined_description="Añade GET /health.")
    )
    for client in _client_with_refiner(api_keys, refiner):
        response = client.post(
            ENDPOINT, json={"description": "algo de salud", "project_hint": "factory"}
        )

        assert response.status_code == 200
        body = response.json()
        assert body["outcome"] == "clear"
        assert body["refined_description"] == "Añade GET /health."
        assert body["questions"] == []
        assert body["reason"] is None


def test_peticion_con_dudas_devuelve_preguntas(auth_env: None, api_keys: dict[Role, str]) -> None:
    refiner = _RefinerFalso(
        RequestRefinement(
            kind=RefinementKind.QUESTIONS,
            questions=(
                RefinementQuestion(question="¿Qué proyecto?", options=("factory", "erp")),
                RefinementQuestion(question="¿Autenticado?"),
            ),
        )
    )
    for client in _client_with_refiner(api_keys, refiner):
        response = client.post(ENDPOINT, json={"description": "haz una pantalla"})

        assert response.status_code == 200
        body = response.json()
        assert body["outcome"] == "questions"
        assert len(body["questions"]) == 2
        assert body["questions"][0]["options"] == ["factory", "erp"]
        assert body["questions"][1]["options"] == []
        assert body["refined_description"] is None


def test_peticion_inviable_devuelve_motivo(auth_env: None, api_keys: dict[Role, str]) -> None:
    refiner = _RefinerFalso(
        RequestRefinement(kind=RefinementKind.UNFEASIBLE, reason="Toca producción.")
    )
    for client in _client_with_refiner(api_keys, refiner):
        response = client.post(ENDPOINT, json={"description": "borra la base de producción"})

        assert response.status_code == 200
        body = response.json()
        assert body["outcome"] == "unfeasible"
        assert body["reason"] == "Toca producción."


def test_reenvia_las_respuestas_previas_al_refinador(
    auth_env: None, api_keys: dict[Role, str]
) -> None:
    refiner = _RefinerFalso(
        RequestRefinement(kind=RefinementKind.CLEAR, refined_description="Consolidada.")
    )
    for client in _client_with_refiner(api_keys, refiner):
        response = client.post(
            ENDPOINT,
            json={
                "description": "algo",
                "answers": [{"question": "¿Proyecto?", "answer": "factory"}],
            },
        )

        assert response.status_code == 200
        assert refiner.last_answers == (
            RefinementAnswer(question="¿Proyecto?", answer="factory"),
        )


# --- Degradación: proveedor del CTO no configurado --------------------------


def test_degrada_a_unavailable_si_el_proveedor_no_esta_configurado(
    operator_client: TestClient,
) -> None:
    """Sin credencial del CTO, el refinamiento no bloquea: responde 'unavailable'.

    Se usa el cliente real (sin overrides): el CTO resuelve al stub del arranque,
    que lanza `NotImplementedAdapterError`, y el endpoint lo degrada limpio.
    """
    response = operator_client.post(
        ENDPOINT, json={"description": "Añadir un endpoint de estado", "project_hint": "factory"}
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "unavailable"


def test_un_fallo_del_agente_es_un_500(auth_env: None, api_keys: dict[Role, str]) -> None:
    """Un JSON inválido tras el reintento (RoleAgentError) sí es un error del servidor."""
    refiner = _RefinerFalso(error=RoleAgentError("no valida"))
    for client in _client_with_refiner(api_keys, refiner, raise_server_exceptions=False):
        response = client.post(ENDPOINT, json={"description": "algo"})

        assert response.status_code == 500


# --- Permiso y validación de entrada ----------------------------------------


def test_refine_exige_permiso_de_planificacion(viewer_client: TestClient) -> None:
    response = viewer_client.post(ENDPOINT, json={"description": "algo"})

    assert response.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"description": ""},
        {"description": "   "},
        {"description": "algo", "project_hint": "produccion"},
    ],
)
def test_peticiones_invalidas_son_rechazadas(
    operator_client: TestClient, payload: dict[str, object]
) -> None:
    response = operator_client.post(ENDPOINT, json=payload)

    assert response.status_code == 422
