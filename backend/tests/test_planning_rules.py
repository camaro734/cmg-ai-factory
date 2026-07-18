"""Tests de las reglas deterministas del Orchestrator v1.

Sin red, sin LLM, sin repositorios externos: solo funciones puras.
"""

from __future__ import annotations

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.services import planning_rules
from app.domain.services.planning_rules import assess

# --- Casos concretos exigidos ---------------------------------------------


def test_actualizar_documentacion_de_despliegue_es_high_pero_no_bloquea() -> None:
    result = assess("Actualizar la documentación de despliegue del backend")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_eliminar_texto_duplicado_del_readme_no_bloquea() -> None:
    result = assess("Eliminar texto duplicado del README")

    assert result.risk is RiskLevel.LOW
    assert result.unblock_condition is None


def test_eliminar_datos_de_produccion_queda_bloqueado() -> None:
    result = assess("Eliminar datos de producción de la base de datos")

    assert result.risk is RiskLevel.BLOCKED
    assert result.unblock_condition
    assert result.agent is AgentRole.SECURITY


def test_analizar_integracion_factusol_no_bloquea() -> None:
    result = assess("Analizar la integración con Factusol")

    assert result.risk is RiskLevel.HIGH
    assert result.project is ProjectKey.ERP
    assert result.unblock_condition is None


def test_sincronizar_factusol_real_queda_bloqueado() -> None:
    result = assess("Sincronizar Factusol real con el ERP")

    assert result.risk is RiskLevel.BLOCKED
    assert result.unblock_condition


def test_mencion_ambigua_de_prod_no_bloquea_pero_exige_aprobacion() -> None:
    result = assess("Revisar la configuración de prod")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_mencion_benigna_de_ssh_en_documentacion_no_bloquea() -> None:
    result = assess("Documentar cómo configurar ssh en el README")

    assert result.risk is not RiskLevel.BLOCKED
    assert result.unblock_condition is None


# --- Límites de palabra ----------------------------------------------------


@pytest.mark.parametrize(
    "description",
    [
        "Actualizar la ficha de producto del catálogo",
        "Mejorar el proceso de alta de productos",
        "Refactorizar la clase Prodigy del importador",
    ],
)
def test_prod_no_coincide_dentro_de_otras_palabras(description: str) -> None:
    result = assess(description)

    assert result.risk is not RiskLevel.BLOCKED
    assert result.risk is not RiskLevel.HIGH


def test_ssh_no_coincide_dentro_de_otras_palabras() -> None:
    assert planning_rules._matches(planning_rules.normalize("sshkeygen wsshw"), ("ssh",)) == ()


# --- Riesgo bajo -----------------------------------------------------------


@pytest.mark.parametrize(
    ("description", "expected_project"),
    [
        ("Añadir un endpoint de estado al backend de la plataforma", ProjectKey.FACTORY),
        ("Corregir un error de formato en el ERP", ProjectKey.ERP),
        ("Refactorizar el parser de telemetría", ProjectKey.TELEMETRY),
    ],
)
def test_tareas_rutinarias_son_low(description: str, expected_project: ProjectKey) -> None:
    result = assess(description)

    assert result.risk is RiskLevel.LOW
    assert result.project is expected_project


# --- Ambigüedad ------------------------------------------------------------


@pytest.mark.parametrize(
    "description",
    ["Algo del sistema", "Esto no va bien", "Lo de siempre"],
)
def test_peticiones_sin_accion_clara_son_medium_y_van_al_cto(description: str) -> None:
    result = assess(description)

    assert result.risk is RiskLevel.MEDIUM
    assert result.agent is AgentRole.CTO


def test_peticion_con_varios_proyectos_se_asigna_a_factory_para_desambiguar() -> None:
    result = assess("Sincronizar el catálogo entre el ERP y telemetría")

    assert result.project is ProjectKey.FACTORY
    assert any("varios proyectos" in reason for reason in result.rationale)


def test_proyecto_no_identificado_va_al_cto_sin_elevar_el_riesgo() -> None:
    result = assess("Corregir una errata en el changelog")

    assert result.risk is RiskLevel.LOW
    assert result.agent is AgentRole.CTO
    assert result.project is ProjectKey.FACTORY


# --- Invariantes por propiedad --------------------------------------------


@pytest.mark.parametrize("topic", planning_rules.SENSITIVE_TOPICS)
def test_todo_tema_sensible_exige_aprobacion(topic: str) -> None:
    """Ningún tema sensible puede acabar en un plan de riesgo bajo."""
    result = assess(f"Revisar {topic} en el proyecto")

    assert result.risk is not RiskLevel.LOW


@pytest.mark.parametrize("action", planning_rules.DESTRUCTIVE_ACTIONS)
def test_accion_destructiva_sobre_produccion_siempre_bloquea(action: str) -> None:
    result = assess(f"{action} la base de datos de producción")

    assert result.risk is RiskLevel.BLOCKED
    assert result.unblock_condition


@pytest.mark.parametrize("action", planning_rules.DESTRUCTIVE_ACTIONS)
def test_accion_destructiva_sobre_documentacion_no_bloquea(action: str) -> None:
    result = assess(f"{action} un comentario obsoleto del README")

    assert result.risk is not RiskLevel.BLOCKED


@pytest.mark.parametrize("system", planning_rules.PRODUCTION_SYSTEMS)
def test_acceso_directo_a_cualquier_sistema_de_produccion_bloquea(system: str) -> None:
    result = assess(f"Conectar con {system} para revisar el estado")

    assert result.risk is RiskLevel.BLOCKED


@pytest.mark.parametrize("system", planning_rules.PRODUCTION_SYSTEMS)
def test_mencionar_un_sistema_de_produccion_sin_acceso_no_bloquea(system: str) -> None:
    result = assess(f"Documentar el funcionamiento de {system}")

    assert result.risk is not RiskLevel.BLOCKED
    assert result.risk is RiskLevel.HIGH


# --- Normalización y determinismo -----------------------------------------


@pytest.mark.parametrize(
    "description",
    [
        "Eliminar datos de producción",
        "ELIMINAR DATOS DE PRODUCCIÓN",
        "eliminar datos de produccion",
        "Eliminar   datos   de   PrOdUcCiÓn",
    ],
)
def test_acentos_y_mayusculas_no_cambian_el_resultado(description: str) -> None:
    assert assess(description).risk is RiskLevel.BLOCKED


@pytest.mark.parametrize(
    "description",
    [
        "Añadir tests al parser de telemetría",
        "Eliminar datos de producción",
        "Algo del sistema",
        "Analizar la integración con Factusol",
    ],
)
def test_la_clasificacion_es_determinista(description: str) -> None:
    assert assess(description) == assess(description)


# --- Selección de agente ---------------------------------------------------


@pytest.mark.parametrize(
    ("description", "expected_agent"),
    [
        ("Añadir tests de cobertura al backend de la plataforma", AgentRole.QA),
        ("Revisar el código del parser de telemetría", AgentRole.REVIEWER),
        ("Priorizar el roadmap de la plataforma", AgentRole.CTO),
        ("Implementar un endpoint nuevo en el backend de la plataforma", AgentRole.DEVELOPER),
        ("Eliminar datos de producción", AgentRole.SECURITY),
    ],
)
def test_seleccion_de_agente(description: str, expected_agent: AgentRole) -> None:
    assert assess(description).agent is expected_agent


def test_todo_agente_tiene_proveedor_y_modelo_asignados() -> None:
    assert set(planning_rules.PROVIDER_BY_ROLE) == set(AgentRole)


def test_ningun_proveedor_se_invoca(monkeypatch: pytest.MonkeyPatch) -> None:
    """Orchestrator v1 no habla con ningún LLM: no debe haber E/S de red."""
    import socket

    def _prohibido(*args: object, **kwargs: object) -> None:
        raise AssertionError("El Orchestrator v1 no debe abrir conexiones de red.")

    monkeypatch.setattr(socket.socket, "connect", _prohibido)

    assess("Analizar la integración con Factusol")
