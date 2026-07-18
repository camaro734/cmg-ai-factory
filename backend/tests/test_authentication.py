"""Tests de autenticación por API key."""

from __future__ import annotations

import hmac
import inspect
import re

import pytest
from fastapi.testclient import TestClient

from app.core.config import ApiKeyEntry
from app.domain.entities.role import Role
from app.infrastructure.auth import api_key_authenticator
from app.infrastructure.auth.api_key_authenticator import ApiKeyAuthenticator
from tests.conftest import new_api_key

PROTECTED = "/api/v1/status"


def _authenticator(*entries: tuple[str, Role, str]) -> ApiKeyAuthenticator:
    return ApiKeyAuthenticator(
        [
            ApiKeyEntry.model_validate({"principal_id": pid, "role": role, "key": key})
            for pid, role, key in entries
        ]
    )


# --- A través de HTTP ------------------------------------------------------


def test_sin_cabecera_devuelve_401(anonymous_client: TestClient) -> None:
    response = anonymous_client.get(PROTECTED)

    assert response.status_code == 401


def test_clave_desconocida_devuelve_401(anonymous_client: TestClient) -> None:
    response = anonymous_client.get(PROTECTED, headers={"X-API-Key": new_api_key()})

    assert response.status_code == 401


def test_la_respuesta_no_distingue_clave_ausente_de_clave_desconocida(
    anonymous_client: TestClient,
) -> None:
    """Distinguirlas confirmaría a un atacante qué claves existen."""
    sin_cabecera = anonymous_client.get(PROTECTED)
    desconocida = anonymous_client.get(PROTECTED, headers={"X-API-Key": new_api_key()})

    assert sin_cabecera.status_code == desconocida.status_code == 401
    assert sin_cabecera.json() == desconocida.json()


def test_clave_correcta_autentica(admin_client: TestClient) -> None:
    response = admin_client.get(PROTECTED)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_la_clave_no_aparece_en_la_respuesta(
    anonymous_client: TestClient, api_keys: dict[Role, str]
) -> None:
    clave = api_keys[Role.ADMIN]

    response = anonymous_client.get(PROTECTED, headers={"X-API-Key": clave})

    assert clave not in response.text
    assert clave not in str(response.headers)


def test_la_clave_no_aparece_en_los_logs(
    anonymous_client: TestClient,
    api_keys: dict[Role, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    clave = api_keys[Role.OPERATOR]

    with caplog.at_level("DEBUG"):
        anonymous_client.post(
            "/api/v1/orchestrator/plan",
            headers={"X-API-Key": clave},
            json={"description": "Corregir una errata"},
        )

    registrado = caplog.text
    assert clave not in registrado
    # Tampoco fragmentos reutilizables ni la cabecera completa.
    assert clave[:8] not in registrado
    assert "X-API-Key" not in registrado


def test_los_logs_registran_identidad_ruta_y_resultado(
    operator_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("INFO"):
        operator_client.post(
            "/api/v1/orchestrator/plan",
            json={"description": "Corregir una errata"},
        )

    assert "test-operator" in caplog.text
    assert "allowed" in caplog.text


def test_las_peticiones_sin_autenticar_se_registran_como_anonymous(
    anonymous_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("INFO"):
        anonymous_client.get(PROTECTED)

    assert "anonymous" in caplog.text
    assert "denied" in caplog.text


# --- El autenticador, directamente -----------------------------------------


def test_credencial_ausente_no_autentica() -> None:
    autenticador = _authenticator(("carlos", Role.ADMIN, new_api_key()))

    assert autenticador.authenticate(None) is None


def test_credencial_incorrecta_no_autentica() -> None:
    autenticador = _authenticator(("carlos", Role.ADMIN, new_api_key()))

    assert autenticador.authenticate(new_api_key()) is None


def test_devuelve_el_principal_y_el_rol_correctos() -> None:
    clave = new_api_key()
    autenticador = _authenticator(
        ("carlos", Role.ADMIN, new_api_key()),
        ("ci-bot", Role.OPERATOR, clave),
    )

    principal = autenticador.authenticate(clave)

    assert principal is not None
    assert principal.principal_id == "ci-bot"
    assert principal.role is Role.OPERATOR


def test_una_clave_que_es_prefijo_de_otra_no_autentica() -> None:
    clave = new_api_key()
    autenticador = _authenticator(("carlos", Role.ADMIN, clave))

    assert autenticador.authenticate(clave[:-1]) is None
    assert autenticador.authenticate(clave + "x") is None


def test_usa_comparacion_resistente_a_temporizacion(monkeypatch: pytest.MonkeyPatch) -> None:
    """La comparación debe pasar por hmac.compare_digest, no por '=='."""
    llamadas: list[int] = []
    original = hmac.compare_digest

    def _espia(a: object, b: object) -> bool:
        llamadas.append(1)
        return original(a, b)  # type: ignore[arg-type]

    monkeypatch.setattr(api_key_authenticator.hmac, "compare_digest", _espia)

    autenticador = _authenticator(("carlos", Role.ADMIN, new_api_key()))
    autenticador.authenticate(new_api_key())

    assert llamadas, "authenticate() no ha usado hmac.compare_digest"


def test_recorre_todas_las_claves_sin_salida_anticipada(monkeypatch: pytest.MonkeyPatch) -> None:
    """Salir en la primera coincidencia filtraría por tiempo cuántas claves hay."""
    comparaciones: list[int] = []
    original = hmac.compare_digest

    def _espia(a: object, b: object) -> bool:
        comparaciones.append(1)
        return original(a, b)  # type: ignore[arg-type]

    monkeypatch.setattr(api_key_authenticator.hmac, "compare_digest", _espia)

    primera = new_api_key()
    autenticador = _authenticator(
        ("uno", Role.ADMIN, primera),
        ("dos", Role.OPERATOR, new_api_key()),
        ("tres", Role.VIEWER, new_api_key()),
    )
    autenticador.authenticate(primera)

    assert len(comparaciones) == 3


def test_el_codigo_del_autenticador_no_usa_break() -> None:
    """Guarda estructural: un `break` reintroduciría la salida anticipada."""
    fuente = inspect.getsource(ApiKeyAuthenticator.authenticate)
    # Se ignoran comentarios y docstring: hablan del `break` sin ejecutarlo.
    codigo = "\n".join(
        linea.split("#")[0] for linea in fuente.splitlines() if not linea.strip().startswith("#")
    )
    codigo = re.sub(r'""".*?"""', "", codigo, flags=re.DOTALL)

    assert "break" not in codigo
    assert "return" not in codigo.split("for ")[1].split("return matched")[0]
