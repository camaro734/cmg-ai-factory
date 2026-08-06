"""El plazo de las rondas del pipeline tiene su propia configuración y techo.

El camino síncrono (RunClaudeAgent.execute) mantiene la petición HTTP abierta y
conserva su techo de 900 s. Las rondas del pipeline corren en segundo plano:
`AFA_PIPELINE_AGENT_TIMEOUT_SECONDS` es más holgado (2700 s por defecto), pero
sigue teniendo techo (3600): una ronda de más de una hora es una tarea que hay
que trocear, no un plazo que subir.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.core.config import (
    MAX_AGENT_TIMEOUT_SECONDS,
    MAX_PIPELINE_AGENT_TIMEOUT_SECONDS,
    load_settings,
)
from tests.conftest import new_api_key


@pytest.fixture(autouse=True)
def _claves(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "AFA_API_KEYS",
        json.dumps([{"principal_id": "carlos", "role": "admin", "key": new_api_key()}]),
    )


def test_por_defecto_2700_y_el_sincrono_conserva_900() -> None:
    settings = load_settings()

    assert settings.pipeline_agent_timeout_seconds == 2700
    assert settings.agent_timeout_seconds == MAX_AGENT_TIMEOUT_SECONDS == 900
    assert MAX_PIPELINE_AGENT_TIMEOUT_SECONDS == 3600


def test_se_puede_subir_hasta_el_techo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AFA_PIPELINE_AGENT_TIMEOUT_SECONDS", "3600")

    assert load_settings().pipeline_agent_timeout_seconds == 3600


@pytest.mark.parametrize("valor", ["0", "-5", "3601"])
def test_fuera_de_rango_impide_arrancar(monkeypatch: pytest.MonkeyPatch, valor: str) -> None:
    monkeypatch.setenv("AFA_PIPELINE_AGENT_TIMEOUT_SECONDS", valor)

    with pytest.raises(ValidationError):
        load_settings()
