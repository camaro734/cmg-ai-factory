"""Ningún secreto puede viajar en un error de validación de la configuración.

Un `SecretStr` enmascara el `repr` del objeto, pero NO el `input` que pydantic
guarda cuando un validador lanza: ese input crudo se sirve por igual por los tres
canales de una `ValidationError` — `str(exc)`, `exc.errors()` y `exc.json()`—.
Estos tests fuerzan un error de validación con un valor MARCADOR bien reconocible
y comprueban que no aparece en ninguno de los tres canales, para `AFA_DATABASE_URL`,
para las API keys y para la clave maestra.

Ver `_raise_masked_config_error` en `app/core/config.py` y el hallazgo B del
informe de revisión de la rama de persistencia.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.core.config import load_settings
from tests.conftest import new_api_key

MARCADOR = "SUPERSECRETO_marcador_de_fuga"


def _canales(exc: ValidationError) -> dict[str, str]:
    """Los tres canales por los que un consumidor puede leer el error."""
    return {
        "str(exc)": str(exc),
        # `default=str` fuerza a texto cualquier `input` no serializable, de modo
        # que un secreto escondido en un objeto tampoco se escaparía del chequeo.
        "exc.errors()": json.dumps(exc.errors(), default=str, ensure_ascii=False),
        "exc.json()": exc.json(),
    }


def _asserta_sin_fuga(exc: ValidationError) -> None:
    for canal, texto in _canales(exc).items():
        assert MARCADOR not in texto, f"El marcador se filtró por {canal}: {texto!r}"


@pytest.fixture
def _una_api_key_valida(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps([{"principal_id": "carlos", "role": "admin", "key": new_api_key()}]),
    )


def test_database_url_invalida_no_filtra_la_contrasena(
    monkeypatch: pytest.MonkeyPatch, _una_api_key_valida: None
) -> None:
    """Esquema no-Postgres con la contraseña marcador embebida en la URL."""
    monkeypatch.setenv("AFA_DATABASE_URL", f"mysql://admin:{MARCADOR}@db.internal:5432/app")

    with pytest.raises(ValidationError) as exc:
        load_settings()

    _asserta_sin_fuga(exc.value)
    # El mensaje sigue siendo útil (no se ha vaciado para ocultar el valor).
    assert "URL de PostgreSQL" in str(exc.value)


def test_api_key_demasiado_corta_no_filtra_la_clave(monkeypatch: pytest.MonkeyPatch) -> None:
    """La clave marcador (por debajo del mínimo) no debe aparecer en el error."""
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps([{"principal_id": "carlos", "role": "admin", "key": MARCADOR}]),
    )

    with pytest.raises(ValidationError) as exc:
        load_settings()

    _asserta_sin_fuga(exc.value)
    assert "al menos" in str(exc.value)


def test_api_keys_duplicadas_no_filtran_la_clave(monkeypatch: pytest.MonkeyPatch) -> None:
    """Una clave válida (larga) pero repetida: tampoco debe viajar en el error."""
    compartida = MARCADOR + "x" * 32  # supera el mínimo, fuerza el chequeo de duplicados
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps(
            [
                {"principal_id": "carlos", "role": "admin", "key": compartida},
                {"principal_id": "ci-bot", "role": "operator", "key": compartida},
            ]
        ),
    )

    with pytest.raises(ValidationError) as exc:
        load_settings()

    _asserta_sin_fuga(exc.value)
    assert "duplicadas" in str(exc.value)


def test_clave_maestra_invalida_no_filtra_su_valor(
    monkeypatch: pytest.MonkeyPatch, _una_api_key_valida: None
) -> None:
    """La clave maestra mal formada no debe aparecer en el error."""
    # Contiene un '@', que no es base64 URL-safe: falla la decodificación.
    monkeypatch.setenv("AFA_CREDENTIALS_MASTER_KEY", f"{MARCADOR}@@@")

    with pytest.raises(ValidationError) as exc:
        load_settings()

    _asserta_sin_fuga(exc.value)
    assert "AFA_CREDENTIALS_MASTER_KEY" in str(exc.value)
