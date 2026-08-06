"""API de aprobación de un clic y despliegue: permisos (ADR 0017).

Lo esencial que se comprueba aquí: un no-admin no puede aprobar, rechazar ni
desplegar. La lógica (fusión, disparo, reversión) está en los tests de casos de
uso; aquí solo el contrato de permisos, que es la barrera.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

EXEC = "exec--x--0123456789ab"


def test_un_operador_no_puede_aprobar_una_entrega(operator_client: TestClient) -> None:
    response = operator_client.post(f"/api/v1/executions/{EXEC}/approve-delivery")
    assert response.status_code == 403


def test_un_operador_no_puede_rechazar_una_entrega(operator_client: TestClient) -> None:
    response = operator_client.post(
        f"/api/v1/executions/{EXEC}/reject-delivery", json={"reason": "no"}
    )
    assert response.status_code == 403


def test_un_operador_no_puede_desplegar(operator_client: TestClient) -> None:
    response = operator_client.post("/api/v1/deploys")
    assert response.status_code == 403


def test_consultar_el_ultimo_despliegue_sin_ninguno_da_404(admin_client: TestClient) -> None:
    response = admin_client.get("/api/v1/deploys/latest")
    assert response.status_code == 404


def test_desplegar_exige_su_propio_permiso() -> None:
    """`deploy:platform` es un permiso distinto de `run:delivery` (reiniciar
    los servicios de la máquina no es abrir un Pull Request), y hoy solo lo
    tiene administración."""
    from app.domain.entities.role import ROLE_PERMISSIONS, Permission, Role

    assert Permission.DEPLOY_PLATFORM in ROLE_PERMISSIONS[Role.ADMIN]
    assert Permission.DEPLOY_PLATFORM not in ROLE_PERMISSIONS[Role.OPERATOR]
    assert Permission.DEPLOY_PLATFORM is not Permission.RUN_DELIVERY
