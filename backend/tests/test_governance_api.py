"""API de gobernanza de bloqueos: permisos y contrato (ADR 0016).

El agente de seguridad no tiene proveedor configurado en los tests, así que
`resolve_block` degrada a la resolución determinista: el endpoint responde 200
igualmente. Aquí se comprueba el contrato HTTP y, sobre todo, que un no-admin no
tiene acceso.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

RESOLVE = "/api/v1/orchestrator/resolve-block"
APPLY = "/api/v1/orchestrator/resolve-block/apply"
EXECUTIONS = "/api/v1/executions"

FRONTERA = "Sincronizar Factusol con el ERP"
MUTACION = "Modifica las credenciales de Factusol"


# --- Acceso: solo administración --------------------------------------------


def test_un_operador_no_puede_resolver_bloqueos(operator_client: TestClient) -> None:
    response = operator_client.post(RESOLVE, json={"description": FRONTERA})
    assert response.status_code == 403


def test_un_operador_no_puede_aplicar_resoluciones(operator_client: TestClient) -> None:
    response = operator_client.post(
        APPLY,
        json={
            "description": FRONTERA,
            "option": {
                "type": "unblock_as_is",
                "title": "x",
                "implication": "y",
                "risk": "high",
                "justification": "z",
            },
        },
    )
    assert response.status_code == 403


# --- resolve-block ----------------------------------------------------------


def test_admin_resuelve_un_bloqueo_frontera(admin_client: TestClient) -> None:
    response = admin_client.post(RESOLVE, json={"description": FRONTERA})
    assert response.status_code == 200
    body = response.json()
    assert body["business_reason"]
    assert 1 <= len(body["options"]) <= 3


def test_resolver_una_peticion_no_bloqueada_da_409(admin_client: TestClient) -> None:
    response = admin_client.post(RESOLVE, json={"description": "Corregir una errata"})
    assert response.status_code == 409


def test_una_mutacion_de_secretos_no_ofrece_desbloqueo(admin_client: TestClient) -> None:
    response = admin_client.post(RESOLVE, json={"description": MUTACION})
    assert response.status_code == 200
    tipos = {o["type"] for o in response.json()["options"]}
    assert "unblock_as_is" not in tipos


# --- apply ------------------------------------------------------------------


def test_admin_desbloquea_una_frontera_y_recibe_plan_ejecutable(admin_client: TestClient) -> None:
    response = admin_client.post(
        APPLY,
        json={
            "description": FRONTERA,
            "option": {
                "type": "unblock_as_is",
                "title": "Desbloquear",
                "implication": "Se ejecuta como alto riesgo.",
                "risk": "high",
                "justification": "El admin confirma que es seguro.",
            },
            "options_offered": ["unblock_as_is", "keep_blocked"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "unblocked"
    assert body["unblocked"] is True
    assert body["executable_plan"] is not None
    assert body["executable_plan"]["risk"] == "high"


def test_desbloquear_una_mutacion_de_secretos_da_409(admin_client: TestClient) -> None:
    response = admin_client.post(
        APPLY,
        json={
            "description": MUTACION,
            "option": {
                "type": "unblock_as_is",
                "title": "Desbloquear",
                "implication": "x",
                "risk": "high",
                "justification": "y",
            },
        },
    )
    assert response.status_code == 409


# --- Desbloqueo en la creación de la ejecución ------------------------------


def test_un_operador_no_puede_crear_una_ejecucion_desbloqueada(
    operator_client: TestClient,
) -> None:
    response = operator_client.post(
        EXECUTIONS,
        json={
            "work_request_id": "wr-x",
            "description": FRONTERA,
            "plan_fingerprint": "a" * 64,
            "unblocked": True,
            "unblock_justification": "lo que sea",
        },
    )
    assert response.status_code == 403


def test_un_desbloqueo_sin_justificacion_se_rechaza(admin_client: TestClient) -> None:
    response = admin_client.post(
        EXECUTIONS,
        json={
            "work_request_id": "wr-x",
            "description": FRONTERA,
            "plan_fingerprint": "a" * 64,
            "unblocked": True,
        },
    )
    assert response.status_code == 422
