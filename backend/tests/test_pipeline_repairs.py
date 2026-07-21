"""Piezas puras del bucle de corrección automática (ADR 0015).

El recorrido de extremo a extremo del bucle vive en `tests/test_pipeline.py`.
Aquí se prueban, sin lanzar nada, las reglas puras: el digest de fallos que
alimenta el prompt de corrección y el acotado de `AFA_PIPELINE_MAX_REPAIRS`.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.domain.entities.command_run import CommandOutput
from app.domain.entities.pipeline import REPAIR_PHASE_ORDER, PipelinePhaseStatus
from app.domain.services import pipeline_rules


def _settings(**overrides: object) -> Settings:
    return Settings(
        api_keys=[{"principal_id": "test", "role": "admin", "key": "k" * 40}],  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )


# --- Digest de fallos para el prompt de corrección --------------------------


def test_el_digest_incluye_el_nombre_y_la_salida_de_cada_verificacion() -> None:
    digest = pipeline_rules.build_failure_digest(
        (
            ("typecheck", CommandOutput(stdout="", stderr="foo.py:3 falta un import")),
            ("test", CommandOutput(stdout="2 tests fallaron", stderr="")),
        )
    )
    assert "typecheck" in digest
    assert "foo.py:3 falta un import" in digest
    assert "test" in digest
    assert "2 tests fallaron" in digest


def test_el_digest_tolera_una_verificacion_sin_salida() -> None:
    digest = pipeline_rules.build_failure_digest((("build", CommandOutput()),))
    assert "build" in digest
    assert "sin salida legible" in digest


def test_el_digest_recorta_una_salida_enorme() -> None:
    enorme = "x" * (pipeline_rules.MAX_FAILURE_EXCERPT_CHARS + 500)
    digest = pipeline_rules.build_failure_digest((("test", CommandOutput(stdout=enorme)),))
    assert "salida recortada" in digest
    assert len(digest) < len(enorme)


def test_las_fases_de_una_ronda_nacen_pendientes_en_orden() -> None:
    fases = pipeline_rules.initial_repair_phases()
    assert tuple(f.name for f in fases) == REPAIR_PHASE_ORDER
    assert all(f.status is PipelinePhaseStatus.PENDING for f in fases)


# --- Acotado de AFA_PIPELINE_MAX_REPAIRS ------------------------------------


def test_el_maximo_de_correcciones_por_defecto_es_dos() -> None:
    assert _settings().pipeline_max_repairs == 2


def test_cero_correcciones_es_valido_desactiva_el_bucle() -> None:
    assert _settings(pipeline_max_repairs=0).pipeline_max_repairs == 0


@pytest.mark.parametrize("valor", [-1, 6, 100])
def test_un_maximo_fuera_de_rango_se_rechaza(valor: int) -> None:
    with pytest.raises(ValidationError):
        _settings(pipeline_max_repairs=valor)
