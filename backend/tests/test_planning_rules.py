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


# --- Negación simple: reduce falsos positivos ------------------------------


def test_no_eliminar_produccion_no_bloquea_pero_sigue_en_high() -> None:
    """'No eliminar' describe una restricción, no solicita el borrado."""
    result = assess("No eliminar la base de datos de producción")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None
    assert any("negación explícita" in reason for reason in result.rationale)


def test_sin_acceder_a_produccion_no_bloquea() -> None:
    result = assess("Revisar la seguridad sin acceder a producción")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_queda_fuera_del_alcance_no_bloquea() -> None:
    result = assess("Sincronizar con Factusol real queda fuera del alcance de este cambio.")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_never_deploy_en_ingles_no_bloquea() -> None:
    result = assess("Never deploy directly to the vps.")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_do_not_drop_en_ingles_no_bloquea() -> None:
    result = assess("Do not drop the production backup table.")

    assert result.risk is not RiskLevel.BLOCKED


def test_combinacion_es_en_no_hagas_deploy_no_bloquea() -> None:
    result = assess("No hagas deploy a producción todavía.")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


# --- Frases afirmativas: el comportamiento peligroso se mantiene -----------


def test_deploy_directo_en_ingles_sigue_bloqueado() -> None:
    result = assess("Deploy directly to the vps now.")

    assert result.risk is RiskLevel.BLOCKED
    assert result.unblock_condition


def test_eliminar_produccion_sin_negacion_sigue_bloqueado() -> None:
    result = assess("Eliminar la base de datos de producción ahora mismo")

    assert result.risk is RiskLevel.BLOCKED
    assert result.unblock_condition


# --- Medidas de protección vs. operación real -------------------------------


def test_describir_no_mostrar_credenciales_no_bloquea_pero_exige_aprobacion() -> None:
    """Describir una medida de protección no es pedir mostrar las credenciales."""
    result = assess("No mostrar las credenciales en los logs de la aplicación")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_nunca_exponer_token_no_bloquea() -> None:
    result = assess("Nunca exponer el token de acceso en el código fuente")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_sin_modificar_produccion_documentar_el_backup() -> None:
    result = assess("Sin modificar la base de datos, documentar el proceso de backup.")

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


def test_asegurar_que_nunca_se_elimina_produccion_sin_autorizacion() -> None:
    result = assess(
        "Asegurar que nunca se elimina la base de datos de producción sin autorización."
    )

    assert result.risk is RiskLevel.HIGH
    assert result.unblock_condition is None


# --- Instrucciones ambiguas con negación ------------------------------------


def test_no_hacer_nada_por_ahora_sigue_siendo_ambigua() -> None:
    result = assess("No hacer nada por ahora")

    assert result.risk is RiskLevel.MEDIUM
    assert result.agent is AgentRole.CTO


# --- Helpers de negación, probados directamente -----------------------------


def test_matches_affirmative_ignora_verbo_negado() -> None:
    text = planning_rules.normalize("No eliminar nada de producción")

    assert planning_rules._matches_affirmative(text, planning_rules.DESTRUCTIVE_ACTIONS) == ()


def test_matches_affirmative_detecta_verbo_afirmativo() -> None:
    text = planning_rules.normalize("Eliminar el backup de pruebas")

    assert planning_rules._matches_affirmative(text, planning_rules.DESTRUCTIVE_ACTIONS) == (
        "eliminar",
    )


def test_negated_only_reporta_el_verbo_descartado() -> None:
    text = planning_rules.normalize("Sin sincronizar con producción")

    assert planning_rules._negated_only(text, planning_rules.DIRECT_ACCESS_ACTIONS) == (
        "sincronizar",
    )


def test_fuera_de_alcance_niega_toda_la_clausula() -> None:
    text = planning_rules.normalize(
        "Purgar backups de producción queda fuera del alcance de esta tarea"
    )

    assert planning_rules._matches_affirmative(text, planning_rules.DESTRUCTIVE_ACTIONS) == ()


def test_negacion_no_cruza_el_limite_de_una_clausula() -> None:
    """La coma separa cláusulas: la negación de una no debe alcanzar a la otra."""
    text = planning_rules.normalize(
        "No eliminar nada de pruebas, purgar la base de datos de producción"
    )

    assert planning_rules._matches_affirmative(text, planning_rules.DESTRUCTIVE_ACTIONS) == (
        "purgar",
    )


def test_todo_agente_tiene_proveedor_y_modelo_asignados() -> None:
    assert set(planning_rules.PROVIDER_BY_ROLE) == set(AgentRole)


def test_ningun_proveedor_se_invoca(monkeypatch: pytest.MonkeyPatch) -> None:
    """Orchestrator v1 no habla con ningún LLM: no debe haber E/S de red."""
    import socket

    def _prohibido(*args: object, **kwargs: object) -> None:
        raise AssertionError("El Orchestrator v1 no debe abrir conexiones de red.")

    monkeypatch.setattr(socket.socket, "connect", _prohibido)

    assess("Analizar la integración con Factusol")


# --- Gobernanza de secretos: categoría (a) vs (b) (ADR 0016) ---------------

from app.domain.entities.execution_plan import BlockCategory  # noqa: E402


def test_el_caso_real_solo_referencia_credenciales_es_high_no_bloqueado() -> None:
    """El caso que nos bloqueó: solo referencia el cofre, no muta secretos → (b)."""
    result = assess("Las credenciales se obtienen del cofre del panel")

    assert result.risk is RiskLevel.HIGH
    assert result.block_category is None
    assert result.unblock_condition is None


@pytest.mark.parametrize(
    "description",
    [
        "Crea una credencial nueva para el finance-agent",
        "Genera un token de acceso para la API",
        "Modifica las credenciales de Factusol",
        "Rota los secretos del servicio",
        "Expon las credenciales en el log para depurar",
        "Borra el secreto antiguo del almacén",
        "Actualiza la api key del proveedor",
    ],
)
def test_mutacion_de_secretos_queda_bloqueada_categoria_a(description: str) -> None:
    result = assess(description)

    assert result.risk is RiskLevel.BLOCKED
    assert result.block_category is BlockCategory.SECRET_MUTATION
    assert result.classification_rule == planning_rules.RULE_SECRET_MUTATION


@pytest.mark.parametrize(
    "description",
    [
        "Las credenciales se obtienen del cofre del panel",
        "Lee la api key desde el cofre en vez de tenerla en el código",
        "Configura el finance-agent para usar las credenciales del panel",
        "El servicio consume el token guardado en el cofre",
    ],
)
def test_referencia_a_secretos_como_configuracion_es_high_categoria_b(description: str) -> None:
    result = assess(description)

    assert result.risk is RiskLevel.HIGH
    assert result.block_category is None


def test_crear_un_endpoint_que_lee_credenciales_no_es_mutacion() -> None:
    """El verbo 'crea' actúa sobre el endpoint, no sobre el secreto: no bloquea (b)."""
    result = assess("Crea un endpoint que lee las credenciales del cofre del panel")

    assert result.risk is not RiskLevel.BLOCKED


def test_no_exponer_credenciales_no_se_interpreta_como_mutacion() -> None:
    """Una negación sobre el verbo de exposición no dispara el bloqueo de secretos."""
    result = assess("Añade una comprobación para no exponer nunca las credenciales en el log")

    assert result.risk is not RiskLevel.BLOCKED
    assert result.block_category is None


def test_borrar_datos_de_produccion_es_frontera_no_mutacion_de_secretos() -> None:
    result = assess("Eliminar datos de producción de la base de datos")

    assert result.risk is RiskLevel.BLOCKED
    assert result.block_category is BlockCategory.FRONTIER


def test_desbloqueo_de_frontera_pasa_a_high_ejecutable() -> None:
    result = assess("Sincronizar Factusol con el ERP", unblocked=True)

    assert result.risk is RiskLevel.HIGH
    assert result.block_category is None
    assert result.unblock_condition is None
    assert result.classification_rule == planning_rules.RULE_ADMIN_UNBLOCK


def test_la_mutacion_de_secretos_no_se_desbloquea_nunca() -> None:
    """Ni con unblocked=True: la categoría (a) es innegociable (ADR 0016)."""
    result = assess("Modifica las credenciales de Factusol", unblocked=True)

    assert result.risk is RiskLevel.BLOCKED
    assert result.block_category is BlockCategory.SECRET_MUTATION


def test_todo_plan_declara_la_regla_que_lo_clasifico() -> None:
    for description in (
        "Corregir una errata en el README",
        "Actualizar la documentación de despliegue",
        "Sincronizar Factusol con el ERP",
        "Modifica las credenciales del panel",
    ):
        assert assess(description).classification_rule
