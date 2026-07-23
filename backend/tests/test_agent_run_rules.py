"""Reglas y entidades del Claude Code Adapter. Dominio puro, sin E/S."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.domain.entities.agent_run import (
    MAX_CHANGED_PATHS,
    AgentRunId,
    AgentRunRecord,
    AgentRunStatus,
    WorkspaceChanges,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.workspace import WorkspaceId
from app.domain.exceptions import DomainValidationError
from app.domain.services import agent_run_rules

AHORA = datetime(2026, 7, 19, 12, 0, tzinfo=UTC)
WORKSPACE = WorkspaceId("erp--ai-task-x--0123456789ab")


def _record(**overrides: object) -> AgentRunRecord:
    base: dict[str, object] = {
        "agent_run_id": AgentRunId("arun--claude--0123456789ab"),
        "agent_run_request_id": "peticion-1",
        "execution_id": "exec--peticion-1--0123456789ab",
        "workspace_id": WORKSPACE,
        "project_key": ProjectKey.ERP,
        "model": "claude-sonnet-5",
        "status": AgentRunStatus.RUNNING,
        "timeout_seconds": 900,
        "started_at": AHORA,
        "requested_by": "test-admin",
        "prompt_digest": "a" * 64,
        "plan_fingerprint": "b" * 64,
        "prompt_chars": 1234,
    }
    base.update(overrides)
    return AgentRunRecord(**base)  # type: ignore[arg-type]


# --- Identificador ----------------------------------------------------------


def test_el_identificador_es_determinista() -> None:
    primero = agent_run_rules.build_agent_run_id("peticion-1")
    segundo = agent_run_rules.build_agent_run_id("peticion-1")
    assert primero == segundo


def test_peticiones_distintas_dan_identificadores_distintos() -> None:
    assert agent_run_rules.build_agent_run_id("a") != agent_run_rules.build_agent_run_id("b")


def test_el_identificador_tiene_la_forma_documentada() -> None:
    identificador = agent_run_rules.build_agent_run_id("peticion-1")
    assert identificador.value.startswith("arun--claude--")
    assert len(identificador.value.split("--")[-1]) == agent_run_rules.HASH_LENGTH


@pytest.mark.parametrize(
    "valor",
    [
        "arun--claude--../../etc/passwd",
        "arun--claude--0123456789ab.json",
        "arun--claude--con/barra",
        "run--claude--0123456789ab",
        "arun--claude--ZZZZZZZZZZZZ",
        "arun--claude--0123",
        "",
    ],
)
def test_un_identificador_mal_formado_se_rechaza(valor: str) -> None:
    """No debe poder expresar una travesía de rutas: da nombre a un fichero."""
    with pytest.raises(DomainValidationError):
        AgentRunId(valor)


# --- Transiciones -----------------------------------------------------------


def test_solo_las_tres_salidas_de_running_estan_permitidas() -> None:
    """Las 16 combinaciones, y solo tres pasan."""
    permitidas = {
        (AgentRunStatus.RUNNING, AgentRunStatus.SUCCEEDED),
        (AgentRunStatus.RUNNING, AgentRunStatus.FAILED),
        (AgentRunStatus.RUNNING, AgentRunStatus.TIMED_OUT),
    }

    combinaciones = [(origen, destino) for origen in AgentRunStatus for destino in AgentRunStatus]
    assert len(combinaciones) == 16

    for origen, destino in combinaciones:
        esperado = (origen, destino) in permitidas
        assert agent_run_rules.can_transition(origen, destino) is esperado, (
            f"Transición {origen.value} -> {destino.value}"
        )


def test_los_tres_desenlaces_son_terminales() -> None:
    for estado in (AgentRunStatus.SUCCEEDED, AgentRunStatus.FAILED, AgentRunStatus.TIMED_OUT):
        assert agent_run_rules.ALLOWED_TRANSITIONS[estado] == frozenset()


# --- Desenlace --------------------------------------------------------------


@pytest.mark.parametrize(
    ("exit_code", "timed_out", "esperado"),
    [
        (0, False, AgentRunStatus.SUCCEEDED),
        (1, False, AgentRunStatus.FAILED),
        (None, False, AgentRunStatus.FAILED),
        (0, True, AgentRunStatus.TIMED_OUT),
        (1, True, AgentRunStatus.TIMED_OUT),
        (None, True, AgentRunStatus.TIMED_OUT),
    ],
)
def test_el_desenlace_depende_del_plazo_antes_que_del_codigo(
    exit_code: int | None, timed_out: bool, esperado: AgentRunStatus
) -> None:
    """Un proceso que hemos matado devuelve algo que no significa nada."""
    assert agent_run_rules.status_for(exit_code, timed_out) is esperado


# --- Invariantes del registro ----------------------------------------------


def test_una_ejecucion_en_curso_no_puede_tener_desenlace() -> None:
    with pytest.raises(DomainValidationError):
        _record(status=AgentRunStatus.RUNNING, exit_code=0)


def test_una_ejecucion_en_curso_no_puede_tener_cambios() -> None:
    """Los cambios se miden cuando el agente termina, no antes."""
    with pytest.raises(DomainValidationError):
        _record(status=AgentRunStatus.RUNNING, changes=WorkspaceChanges())


def test_una_ejecucion_terminada_debe_registrar_cuando_acabo() -> None:
    with pytest.raises(DomainValidationError):
        _record(status=AgentRunStatus.SUCCEEDED, exit_code=0)


def test_succeeded_exige_codigo_cero() -> None:
    with pytest.raises(DomainValidationError):
        _record(
            status=AgentRunStatus.SUCCEEDED,
            exit_code=1,
            finished_at=AHORA,
            duration_ms=10,
        )


def test_failed_no_puede_tener_codigo_cero() -> None:
    with pytest.raises(DomainValidationError):
        _record(
            status=AgentRunStatus.FAILED,
            exit_code=0,
            finished_at=AHORA,
            duration_ms=10,
        )


def test_timed_out_no_guarda_codigo_de_salida() -> None:
    """Guardarlo haría creer que el agente terminó por su cuenta."""
    with pytest.raises(DomainValidationError):
        _record(
            status=AgentRunStatus.TIMED_OUT,
            exit_code=137,
            finished_at=AHORA,
            duration_ms=10,
        )


def test_timed_out_sin_codigo_es_valido() -> None:
    record = _record(status=AgentRunStatus.TIMED_OUT, finished_at=AHORA, duration_ms=10)
    assert record.exit_code is None


@pytest.mark.parametrize(
    "campo",
    ["agent_run_request_id", "execution_id", "requested_by", "model", "prompt_digest"],
)
def test_los_campos_obligatorios_no_pueden_estar_en_blanco(campo: str) -> None:
    with pytest.raises(DomainValidationError):
        _record(**{campo: "   "})


def test_el_registro_no_tiene_campo_para_la_descripcion_ni_el_prompt() -> None:
    """La garantía es estructural: no hay dónde guardarlos.

    Si algún día alguien quisiera persistir la descripción, tendría que añadir un
    campo — y eso se ve en el diff.
    """
    campos = set(AgentRunRecord.__dataclass_fields__)
    assert "description" not in campos
    assert "prompt" not in campos
    assert "diff" not in campos
    assert "argv" not in campos
    assert "env" not in campos


# --- Resumen de cambios -----------------------------------------------------


def test_una_ruta_absoluta_en_los_cambios_se_rechaza() -> None:
    with pytest.raises(DomainValidationError):
        WorkspaceChanges(paths=("/opt/cmg-ai-factory/workspaces/erp/x.py",))


def test_una_ruta_que_sale_del_workspace_se_rechaza() -> None:
    with pytest.raises(DomainValidationError):
        WorkspaceChanges(paths=("../../etc/passwd",))


def test_una_ruta_relativa_normal_se_acepta() -> None:
    """Son la parte útil y no revelan nada de la máquina."""
    cambios = WorkspaceChanges(paths=("backend/app/main.py", "README.md"))
    assert cambios.paths == ("backend/app/main.py", "README.md")


def test_los_recuentos_no_pueden_ser_negativos() -> None:
    with pytest.raises(DomainValidationError):
        WorkspaceChanges(lines_added=-1)


def test_no_se_pueden_listar_mas_rutas_que_el_maximo() -> None:
    with pytest.raises(DomainValidationError):
        WorkspaceChanges(paths=tuple(f"f{i}.py" for i in range(MAX_CHANGED_PATHS + 1)))


def test_un_resumen_vacio_significa_que_no_cambio_nada() -> None:
    cambios = WorkspaceChanges()
    assert cambios.is_empty
    assert cambios.total_files == 0


def test_el_total_de_ficheros_suma_las_tres_categorias() -> None:
    cambios = WorkspaceChanges(files_modified=2, files_created=3, files_deleted=1)
    assert cambios.total_files == 6
    assert not cambios.is_empty


# --- Avisos -----------------------------------------------------------------


def test_terminar_bien_sin_cambios_avisa() -> None:
    avisos = agent_run_rules.warnings_for(AgentRunStatus.SUCCEEDED, WorkspaceChanges())
    assert agent_run_rules.NO_CHANGES_WARNING in avisos


def test_terminar_bien_con_cambios_no_avisa() -> None:
    avisos = agent_run_rules.warnings_for(
        AgentRunStatus.SUCCEEDED, WorkspaceChanges(files_modified=1)
    )
    assert avisos == ()


def test_el_plazo_vencido_siempre_avisa() -> None:
    """Puede haber dejado ficheros a medias."""
    avisos = agent_run_rules.warnings_for(AgentRunStatus.TIMED_OUT, WorkspaceChanges())
    assert agent_run_rules.TIMED_OUT_WARNING in avisos


def test_fallar_habiendo_tocado_ficheros_avisa() -> None:
    avisos = agent_run_rules.warnings_for(AgentRunStatus.FAILED, WorkspaceChanges(files_created=2))
    assert agent_run_rules.FAILED_WITH_CHANGES_WARNING in avisos


def test_fallar_sin_tocar_nada_no_avisa() -> None:
    avisos = agent_run_rules.warnings_for(AgentRunStatus.FAILED, WorkspaceChanges())
    assert avisos == ()


# --- Huella del prompt ------------------------------------------------------


def test_la_huella_del_prompt_es_determinista_y_completa() -> None:
    """Huella completa, no corta: aquí no hay que meterla en un nombre de fichero."""
    huella = agent_run_rules.prompt_digest("hola")
    assert huella == agent_run_rules.prompt_digest("hola")
    assert len(huella) == 64


def test_prompts_distintos_dan_huellas_distintas() -> None:
    assert agent_run_rules.prompt_digest("a") != agent_run_rules.prompt_digest("b")


# --- Capacidad y proveedor --------------------------------------------------


def test_la_capacidad_exigida_es_modify_code() -> None:
    """Es lo que significa modificar ficheros por cuenta de un agente."""
    assert agent_run_rules.REQUIRED_CAPABILITY.value == "modify_code"


def test_el_proveedor_exigido_es_anthropic() -> None:
    """Este adaptador solo sabe lanzar Claude Code."""
    assert agent_run_rules.REQUIRED_PROVIDER == "anthropic"


# --- Detección de límite de uso (429) ---------------------------------------

_LIMITE_JSON = (
    '{"type":"result","subtype":"success","is_error":true,"api_error_status":429,'
    '"result":"You\'ve hit your session limit · resets 6:50pm (UTC)",'
    '"terminal_reason":"api_error"}'
)


def test_detecta_limite_de_uso_por_api_error_status() -> None:
    assert agent_run_rules.indicates_usage_limit(_LIMITE_JSON) is True


def test_detecta_limite_de_uso_por_mensaje_de_sesion() -> None:
    salida = '{"type":"result","result":"You have hit your session limit, try later"}'
    assert agent_run_rules.indicates_usage_limit(salida) is True


def test_detecta_limite_de_uso_en_texto_no_json() -> None:
    assert agent_run_rules.indicates_usage_limit("error: usage limit reached") is True


def test_un_fallo_normal_no_es_limite_de_uso() -> None:
    salida = '{"type":"result","subtype":"error","is_error":true,"result":"tests failed"}'
    assert agent_run_rules.indicates_usage_limit(salida) is False


def test_salida_vacia_no_es_limite_de_uso() -> None:
    assert agent_run_rules.indicates_usage_limit("") is False


def test_un_429_ajeno_al_limite_de_sesion_se_reconoce() -> None:
    """Cualquier 429 del proveedor es un límite de uso, se describa como se describa."""
    assert agent_run_rules.indicates_usage_limit('{"api_error_status": 429}') is True
