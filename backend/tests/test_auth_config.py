"""Tests de la configuración de API keys.

Una configuración inválida debe impedir el arranque, no fallar en la primera
petición. Todas las claves se generan aquí en tiempo de ejecución.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.core.config import MIN_API_KEY_LENGTH, load_settings
from app.main import create_app
from tests.conftest import new_api_key


def _set_keys(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("AFA_API_KEYS", raw)


def _entry(principal_id: str = "carlos", role: str = "admin", key: str | None = None) -> dict:
    # `key or ...` sería un error: la cadena vacía es un caso de prueba válido.
    return {
        "principal_id": principal_id,
        "role": role,
        "key": new_api_key() if key is None else key,
    }


def test_configuracion_valida_carga(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, json.dumps([_entry(), _entry("ci-bot", "operator")]))

    settings = load_settings()

    assert len(settings.api_keys) == 2
    assert settings.api_keys[0].principal_id == "carlos"


@pytest.mark.parametrize(
    ("caso", "raw"),
    [
        ("json_invalido", "esto no es json"),
        ("json_truncado", '[{"principal_id": "carlos",'),
        ("no_es_lista", '{"principal_id": "carlos"}'),
        ("lista_vacia", "[]"),
    ],
)
def test_configuracion_malformada_impide_arrancar(
    monkeypatch: pytest.MonkeyPatch, caso: str, raw: str
) -> None:
    _set_keys(monkeypatch, raw)

    with pytest.raises(Exception):  # noqa: B017 - pydantic-settings varía el tipo
        load_settings()


def test_clave_vacia_es_rechazada(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, json.dumps([_entry(key="")]))

    with pytest.raises(ValidationError):
        load_settings()


def test_clave_demasiado_corta_es_rechazada(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, json.dumps([_entry(key="x" * (MIN_API_KEY_LENGTH - 1))]))

    with pytest.raises(ValidationError):
        load_settings()


def test_rol_invalido_es_rechazado(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, json.dumps([_entry(role="superadmin")]))

    with pytest.raises(ValidationError):
        load_settings()


def test_principal_en_blanco_es_rechazado(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, json.dumps([_entry(principal_id="   ")]))

    with pytest.raises(ValidationError):
        load_settings()


def test_principal_duplicado_es_rechazado(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_keys(monkeypatch, json.dumps([_entry("carlos"), _entry("carlos", "viewer")]))

    with pytest.raises(ValidationError, match="principal_id duplicados"):
        load_settings()


def test_clave_duplicada_es_rechazada(monkeypatch: pytest.MonkeyPatch) -> None:
    compartida = new_api_key()
    _set_keys(
        monkeypatch,
        json.dumps([_entry("carlos", key=compartida), _entry("ci-bot", "operator", compartida)]),
    )

    with pytest.raises(ValidationError, match="duplicadas"):
        load_settings()


def test_sin_claves_configuradas_no_arranca(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AFA_API_KEYS", raising=False)

    with pytest.raises(ValidationError, match="al menos una API key"):
        load_settings()


def test_la_aplicacion_no_se_construye_con_configuracion_invalida(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El fallo ocurre al construir la app, no en la primera petición."""
    _set_keys(monkeypatch, "[]")

    with pytest.raises(ValidationError):
        create_app()


# --- La clave no debe filtrarse ni por repr ni al serializar ---------------


def test_la_clave_no_aparece_en_repr_ni_al_serializar(monkeypatch: pytest.MonkeyPatch) -> None:
    secreto = new_api_key()
    _set_keys(monkeypatch, json.dumps([_entry(key=secreto)]))

    settings = load_settings()

    assert secreto not in repr(settings)
    assert secreto not in str(settings)
    assert secreto not in repr(settings.api_keys[0])
    assert secreto not in settings.model_dump_json()


def test_el_mensaje_de_error_no_incluye_la_clave(monkeypatch: pytest.MonkeyPatch) -> None:
    corta = "x" * (MIN_API_KEY_LENGTH - 1)
    _set_keys(monkeypatch, json.dumps([_entry(key=corta)]))

    with pytest.raises(ValidationError) as error:
        load_settings()

    assert corta not in str(error.value)
