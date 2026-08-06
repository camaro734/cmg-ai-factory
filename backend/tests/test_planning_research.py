"""Clasificación con / sin investigación previa de una tarea (ADR 0020).

La heurística de `planning_rules` deduce `research` de un vocabulario cerrado;
el usuario puede forzarla con el toggle "Investigar antes"
(`research_override`); un plan bloqueado nunca lleva investigación.
"""

from __future__ import annotations

import pytest

from app.domain.entities.execution_plan import RiskLevel
from app.domain.services import planning_rules


@pytest.mark.parametrize(
    "descripcion",
    [
        "Investiga qué librería de gráficos encaja mejor en el panel",
        "Compara alternativas de cola de trabajos para el backend",
        "Evalúa las mejores prácticas de paginación en la API",
        "Haz una comparativa de frameworks antes de decidir",
        "Estudia el estado del arte en OCR de albaranes",
    ],
)
def test_una_tarea_que_pide_comparar_o_evaluar_lleva_investigacion(descripcion: str) -> None:
    assert planning_rules.assess(descripcion).research is True


@pytest.mark.parametrize(
    "descripcion",
    [
        "Corrige el cálculo del IVA en las facturas",
        "Añade un endpoint de salud al backend",
        "Escribe pruebas para el servicio de inventario",
        "Renombra el módulo de utilidades",
    ],
)
def test_una_tarea_directa_no_lleva_investigacion(descripcion: str) -> None:
    assert planning_rules.assess(descripcion).research is False


def test_el_toggle_investigar_antes_fuerza_la_fase() -> None:
    evaluacion = planning_rules.assess("Corrige el cálculo del IVA", research_override=True)
    assert evaluacion.research is True


def test_el_toggle_puede_quitar_la_fase_a_una_tarea_de_investigacion() -> None:
    evaluacion = planning_rules.assess(
        "Compara alternativas de cola de trabajos", research_override=False
    )
    assert evaluacion.research is False


def test_un_plan_bloqueado_nunca_lleva_investigacion_aunque_se_fuerce() -> None:
    evaluacion = planning_rules.assess(
        "Borra la base de datos de producción",
        research_override=True,
    )
    assert evaluacion.risk is RiskLevel.BLOCKED
    assert evaluacion.research is False


def test_la_clasificacion_de_investigacion_es_determinista() -> None:
    a = planning_rules.assess("Investiga qué librería de PDF usar")
    b = planning_rules.assess("Investiga qué librería de PDF usar")
    assert a.research == b.research is True


def test_investigacion_y_visual_son_independientes() -> None:
    evaluacion = planning_rules.assess(
        "Investiga qué librería de gráficos usar y rediseña la pantalla del panel"
    )
    assert evaluacion.research is True
    assert evaluacion.visual is True
