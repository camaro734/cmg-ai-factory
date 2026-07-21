"""Validación de `AFA_DATABASE_URL` (ADR 0012).

La persistencia es opcional: sin la variable, o con ella en blanco, la fábrica
usa JSON. Con un esquema de Postgres válido, se acepta; con otro esquema, el
proceso no arranca. La URL nunca se expone en un mensaje de error (lleva
contraseña embebida): estos tests comprueban la decisión, no el valor.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.core.config import load_settings
from tests.conftest import new_api_key


@pytest.fixture(autouse=True)
def _minimal_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    """`Settings` exige al menos una API key para construirse."""
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps([{"principal_id": "carlos", "role": "admin", "key": new_api_key()}]),
    )


def test_sin_database_url_es_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AFA_DATABASE_URL", raising=False)
    assert load_settings().database_url is None


def test_database_url_en_blanco_es_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """`AFA_DATABASE_URL=` (por ejemplo, del compose sin valor) => usa JSON."""
    monkeypatch.setenv("AFA_DATABASE_URL", "   ")
    assert load_settings().database_url is None


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@localhost:5432/db",
        "postgres://u:p@localhost:5432/db",
        "postgresql+psycopg://u:p@localhost:5432/db",
    ],
)
def test_database_url_postgres_se_acepta(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("AFA_DATABASE_URL", url)
    settings = load_settings()
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == url


@pytest.mark.parametrize(
    "url",
    [
        "mysql://u:p@localhost/db",
        "sqlite:///local.db",
        "http://localhost:5432",
    ],
)
def test_database_url_no_postgres_impide_arrancar(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("AFA_DATABASE_URL", url)
    with pytest.raises(ValidationError):
        load_settings()


def test_el_error_no_expone_la_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """El mensaje no debe contener la contraseña embebida en la URL."""
    monkeypatch.setenv("AFA_DATABASE_URL", "mysql://user:s3cr3t@localhost/db")
    with pytest.raises(ValidationError) as exc:
        load_settings()
    assert "s3cr3t" not in str(exc.value)
