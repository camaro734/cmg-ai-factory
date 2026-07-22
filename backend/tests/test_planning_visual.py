"""Clasificación visual / no visual de una tarea (ADR 0019).

La heurística de `planning_rules` deduce `visual` de un vocabulario cerrado; el
usuario puede forzarla con `visual_override`; un plan bloqueado nunca es visual.
"""

from __future__ import annotations

import pytest

from app.domain.entities.execution_plan import RiskLevel
from app.domain.services import planning_rules


@pytest.mark.parametrize(
    "descripcion",
    [
        "Rediseña la pantalla de login",
        "Cambia los colores del botón principal",
        "Nueva vista de listado con mejor layout",
        "Ajusta la tipografía y el estilo del formulario",
        "Maquetar la landing del producto",
        "Mejora la interfaz de usuario del panel",
    ],
)
def test_una_tarea_de_interfaz_se_clasifica_como_visual(descripcion: str) -> None:
    assert planning_rules.assess(descripcion).visual is True


@pytest.mark.parametrize(
    "descripcion",
    [
        "Corrige el cálculo del IVA en las facturas",
        "Añade un endpoint de salud al backend",
        "Optimiza la consulta de pedidos en la base de datos de pruebas",
        "Escribe pruebas para el servicio de inventario",
    ],
)
def test_una_tarea_sin_interfaz_no_es_visual(descripcion: str) -> None:
    assert planning_rules.assess(descripcion).visual is False


def test_el_usuario_puede_forzar_visual_en_una_tarea_no_visual() -> None:
    evaluacion = planning_rules.assess("Corrige el cálculo del IVA", visual_override=True)
    assert evaluacion.visual is True


def test_el_usuario_puede_forzar_no_visual_en_una_tarea_de_interfaz() -> None:
    evaluacion = planning_rules.assess("Rediseña la pantalla de login", visual_override=False)
    assert evaluacion.visual is False


def test_un_plan_bloqueado_nunca_es_visual_aunque_se_fuerce() -> None:
    # Una petición que muta secretos se bloquea (categoría a, ADR 0016): aunque el
    # usuario fuerce visual, un plan bloqueado no propone fase de diseño.
    evaluacion = planning_rules.assess(
        "Cambia la API key del estilo del panel y súbela",
        visual_override=True,
    )
    assert evaluacion.risk is RiskLevel.BLOCKED
    assert evaluacion.visual is False


def test_la_clasificacion_visual_es_determinista() -> None:
    a = planning_rules.assess("Rediseña la pantalla de inventario")
    b = planning_rules.assess("Rediseña la pantalla de inventario")
    assert a.visual == b.visual is True
