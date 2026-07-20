"""Execution Engine: ciclo completo sobre registro y repositorio reales.

Todo ocurre en tmp_path. Ningún test toca /opt/cmg-ai-factory, ni la red, ni
ningún LLM.

Descripciones usadas y el riesgo que producen las reglas (ADR 0004):

- "Corregir un error en el formulario de facturas"  -> low     (nace `ready`)
- "Actualizar la documentacion del despliegue..."   -> high    (nace `pending_approval`)
- "Borrar la base de datos de produccion"           -> blocked (no crea ejecución)
"""

from __future__ import annotations

import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.application.use_cases.execution_commands import (
    HIGH_RISK_CONFIRMATION_PHRASE,
    ApproveExecution,
    CancelExecution,
    CreateExecution,
    PrepareExecution,
)
from app.application.use_cases.execution_queries import GetExecution, ListExecutions
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.exceptions import ConflictError, NotFoundError
from app.domain.entities.execution import Execution, ExecutionStatus
from app.domain.entities.execution_plan import PlanStepKind
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.exceptions import DomainValidationError
from app.domain.services import execution_rules
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry

TAREA_LOW = "Corregir un error en el formulario de facturas"
TAREA_HIGH = "Actualizar la documentacion del despliegue en produccion"
TAREA_BLOQUEADA = "Borrar la base de datos de produccion"


def huella_de(planificador: PlanWorkRequest, work_request_id: str, description: str) -> str:
    """La huella que calcularía un cliente honesto sobre el plan que recibió."""
    plan = planificador.execute(
        WorkRequest(id=work_request_id, description=description, project_hint=ProjectKey.ERP)
    )
    return execution_rules.plan_fingerprint(plan)


def crear(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    work_request_id: str = "req-1",
    description: str = TAREA_LOW,
    created_by: str = "test-admin",
) -> Execution:
    return crear_ejecucion.execute(
        work_request_id=work_request_id,
        description=description,
        project_hint=ProjectKey.ERP,
        plan_fingerprint=huella_de(planificador, work_request_id, description),
        created_by=created_by,
    )


# --- Creación ---------------------------------------------------------------


def test_una_tarea_de_riesgo_bajo_nace_lista(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)

    assert ejecucion.record.status is ExecutionStatus.READY
    assert ejecucion.record.requires_human_approval is False
    assert ejecucion.record.workspace_id is None


def test_una_tarea_de_riesgo_alto_nace_pendiente_de_aprobacion(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)

    assert ejecucion.record.status is ExecutionStatus.PENDING_APPROVAL
    assert ejecucion.record.requires_human_approval is True


def test_la_autoria_no_se_toma_del_cliente(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, created_by="quien-llama")

    assert ejecucion.record.created_by == "quien-llama"


def test_un_plan_bloqueado_no_crea_ejecucion(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
) -> None:
    with pytest.raises(ConflictError) as error:
        crear(crear_ejecucion, planificador, description=TAREA_BLOQUEADA)

    assert "bloqueado" in str(error.value).lower()
    # La condición de desbloqueo se muestra: la escribimos nosotros.
    assert "desbloquearlo" in str(error.value)
    assert execution_registry.list_all() == ()


def test_una_peticion_sin_descripcion_es_error_de_validacion(
    crear_ejecucion: CreateExecution,
) -> None:
    with pytest.raises(DomainValidationError):
        crear_ejecucion.execute(
            work_request_id="req-1",
            description="   ",
            project_hint=ProjectKey.ERP,
            plan_fingerprint="0" * 64,
            created_by="test-admin",
        )


# --- La huella: el cliente no puede imponer su plan --------------------------


def test_una_huella_que_no_coincide_se_rechaza_sin_dejar_rastro(
    crear_ejecucion: CreateExecution, execution_registry: JsonExecutionRegistry
) -> None:
    with pytest.raises(ConflictError) as error:
        crear_ejecucion.execute(
            work_request_id="req-1",
            description=TAREA_LOW,
            project_hint=ProjectKey.ERP,
            plan_fingerprint="a" * 64,
            created_by="test-admin",
        )

    assert "no coincide" in str(error.value)
    assert execution_registry.list_all() == ()


def test_no_se_puede_rebajar_el_riesgo_cambiando_la_descripcion(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    """Huella de una tarea inocua + descripción peligrosa: el plan recalculado manda.

    Es el ataque que justifica todo el mecanismo: quien llama intenta que se
    ejecute una tarea de riesgo alto presentando la huella de una de riesgo bajo.
    """
    huella_inocua = huella_de(planificador, "req-1", TAREA_LOW)

    with pytest.raises(ConflictError) as error:
        crear_ejecucion.execute(
            work_request_id="req-1",
            description=TAREA_HIGH,
            project_hint=ProjectKey.ERP,
            plan_fingerprint=huella_inocua,
            created_by="test-admin",
        )

    assert "no coincide" in str(error.value)


def test_el_riesgo_registrado_es_el_recalculado_no_el_declarado(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)

    # El cliente no tiene forma de enviar 'risk': solo puede salir del servidor.
    assert ejecucion.record.risk.value == "high"
    assert ejecucion.record.requires_human_approval is True


# --- Duplicados -------------------------------------------------------------


def test_no_se_permiten_dos_ejecuciones_para_la_misma_peticion(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    crear(crear_ejecucion, planificador)

    with pytest.raises(ConflictError) as error:
        crear(crear_ejecucion, planificador)

    assert "Ya existe una ejecución" in str(error.value)


def test_una_ejecucion_cancelada_no_se_reutiliza(
    crear_ejecucion: CreateExecution,
    cancelar_ejecucion: CancelExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)
    cancelar_ejecucion.execute(ejecucion.record.execution_id.value, cancelled_by="test-admin")

    with pytest.raises(ConflictError):
        crear(crear_ejecucion, planificador)


def test_el_registro_no_se_sobrescribe_aunque_falle_la_comprobacion_previa(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simula la carrera: dos peticiones simultáneas pasan la comprobación previa.

    `save_new` usa O_EXCL, así que la segunda falla en el sistema de ficheros y
    no pisa el registro de la primera.
    """
    primera = crear(crear_ejecucion, planificador)

    # La comprobación previa dice que no existe; la exclusividad de save_new es
    # lo único que queda en pie.
    monkeypatch.setattr(execution_registry, "get", lambda _: None)

    with pytest.raises(ConflictError):
        crear(crear_ejecucion, planificador, created_by="otro")

    monkeypatch.undo()
    guardada = execution_registry.get(primera.record.execution_id)
    assert guardada is not None
    assert guardada.created_by == "test-admin"


# --- Aprobación -------------------------------------------------------------


def test_aprobar_pasa_de_pendiente_a_lista(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)

    aprobada = aprobar_ejecucion.execute(
        ejecucion.record.execution_id.value,
        approved_by="carlos",
        confirmed=True,
        confirmation_phrase=HIGH_RISK_CONFIRMATION_PHRASE,
    )

    assert aprobada.record.status is ExecutionStatus.READY
    assert aprobada.record.approved_by == "carlos"
    assert aprobada.record.approved_at is not None


def test_aprobar_un_riesgo_alto_sin_confirmacion_reforzada_es_409(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)

    with pytest.raises(ConflictError):
        aprobar_ejecucion.execute(ejecucion.record.execution_id.value, approved_by="carlos")


def test_aprobar_un_riesgo_alto_con_frase_incorrecta_es_409(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)

    with pytest.raises(ConflictError):
        aprobar_ejecucion.execute(
            ejecucion.record.execution_id.value,
            approved_by="carlos",
            confirmed=True,
            confirmation_phrase="lo apruebo",
        )


def test_aprobar_un_riesgo_bajo_no_exige_confirmacion_reforzada(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    planificador: PlanWorkRequest,
) -> None:
    """Solo riesgo alto exige confirmación reforzada; medio se aprueba sin ella."""
    ejecucion = crear(crear_ejecucion, planificador, description="Algo del sistema")

    aprobada = aprobar_ejecucion.execute(ejecucion.record.execution_id.value, approved_by="carlos")

    assert aprobada.record.status is ExecutionStatus.READY


def test_no_se_puede_aprobar_una_ejecucion_ya_lista(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)

    with pytest.raises(ConflictError):
        aprobar_ejecucion.execute(ejecucion.record.execution_id.value, approved_by="carlos")


def test_no_se_puede_aprobar_una_ejecucion_cancelada(
    crear_ejecucion: CreateExecution,
    aprobar_ejecucion: ApproveExecution,
    cancelar_ejecucion: CancelExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)
    cancelar_ejecucion.execute(ejecucion.record.execution_id.value, cancelled_by="test-admin")

    with pytest.raises(ConflictError):
        aprobar_ejecucion.execute(ejecucion.record.execution_id.value, approved_by="carlos")


# --- Preparación ------------------------------------------------------------


def test_preparar_crea_el_workspace_y_deja_la_ejecucion_preparada(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)

    preparada = preparar_ejecucion.execute(
        ejecucion.record.execution_id.value, prepared_by="test-admin"
    )

    assert preparada.record.status is ExecutionStatus.PREPARED
    assert preparada.record.workspace_id is not None


def test_no_se_puede_preparar_sin_aprobacion_previa(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    proyecto_con_workspaces: object,
) -> None:
    """El caso que justifica el estado `pending_approval`: nada se crea sin aprobar."""
    ejecucion = crear(crear_ejecucion, planificador, description=TAREA_HIGH)

    with pytest.raises(ConflictError):
        preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")


def test_preparar_dos_veces_se_rechaza(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)
    preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")

    with pytest.raises(ConflictError):
        preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")


def test_si_falla_la_creacion_del_workspace_la_ejecucion_queda_fallida(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
    crear_workspace: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)

    def explota(**_: object) -> None:
        raise RuntimeError("/opt/ruta/secreta: fatal: stderr de git")

    monkeypatch.setattr(crear_workspace, "execute", explota)

    with pytest.raises(ConflictError) as error:
        preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")

    # El mensaje hacia fuera es nuestro: ni rutas, ni stderr.
    assert "/opt/ruta/secreta" not in str(error.value)
    assert "stderr" not in str(error.value)

    fallida = execution_registry.get(ejecucion.record.execution_id)
    assert fallida is not None
    assert fallida.status is ExecutionStatus.FAILED
    assert fallida.failure_reason is not None
    assert "/opt/ruta/secreta" not in fallida.failure_reason


def test_una_ejecucion_fallida_no_se_reintenta(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    crear_workspace: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)

    def explota(**_: object) -> None:
        raise RuntimeError("fallo")

    monkeypatch.setattr(crear_workspace, "execute", explota)
    with pytest.raises(ConflictError):
        preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")

    monkeypatch.undo()
    with pytest.raises(ConflictError):
        preparar_ejecucion.execute(ejecucion.record.execution_id.value, prepared_by="test-admin")


# --- Cancelación ------------------------------------------------------------


def test_cancelar_antes_de_preparar_no_escribe_nada_en_el_repositorio(
    crear_ejecucion: CreateExecution,
    cancelar_ejecucion: CancelExecution,
    planificador: PlanWorkRequest,
    repositorio_temporal: Path,
) -> None:
    """Lo que pide el hito: cancelar antes de que se modifique una línea de código."""
    antes = _huella_del_repositorio(repositorio_temporal)

    ejecucion = crear(crear_ejecucion, planificador)
    cancelada = cancelar_ejecucion.execute(
        ejecucion.record.execution_id.value, cancelled_by="test-admin"
    )

    assert cancelada.record.status is ExecutionStatus.CANCELLED
    assert cancelada.record.workspace_id is None
    assert _huella_del_repositorio(repositorio_temporal) == antes


def test_cancelar_una_ejecucion_preparada_conserva_workspace_y_rama(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    cancelar_ejecucion: CancelExecution,
    planificador: PlanWorkRequest,
    workspace_registry: object,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)
    preparada = preparar_ejecucion.execute(
        ejecucion.record.execution_id.value, prepared_by="test-admin"
    )
    workspace_id = preparada.record.workspace_id
    assert workspace_id is not None

    cancelada = cancelar_ejecucion.execute(
        ejecucion.record.execution_id.value, cancelled_by="test-admin"
    )

    assert cancelada.record.status is ExecutionStatus.CANCELLED
    # El workspace se devuelve para que un admin decida, y sigue existiendo.
    assert cancelada.record.workspace_id == workspace_id
    assert workspace_registry.get(workspace_id) is not None  # type: ignore[attr-defined]
    assert execution_rules.WORKSPACE_PRESERVED_WARNING in cancelada.warnings


def test_cancelar_dos_veces_se_rechaza(
    crear_ejecucion: CreateExecution,
    cancelar_ejecucion: CancelExecution,
    planificador: PlanWorkRequest,
) -> None:
    ejecucion = crear(crear_ejecucion, planificador)
    cancelar_ejecucion.execute(ejecucion.record.execution_id.value, cancelled_by="test-admin")

    with pytest.raises(ConflictError):
        cancelar_ejecucion.execute(ejecucion.record.execution_id.value, cancelled_by="test-admin")


# --- Consultas --------------------------------------------------------------


def test_consultar_una_ejecucion_inexistente_es_404(
    execution_registry: JsonExecutionRegistry,
) -> None:
    with pytest.raises(NotFoundError):
        GetExecution(execution_registry).execute("exec--no-existe--0123456789ab")


def test_un_identificador_mal_formado_tambien_es_404(
    execution_registry: JsonExecutionRegistry,
) -> None:
    """No se distingue de un inexistente: no se confirma qué identificadores existen."""
    with pytest.raises(NotFoundError):
        GetExecution(execution_registry).execute("../../etc/passwd")


def test_el_listado_incluye_las_ejecuciones_creadas(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
) -> None:
    crear(crear_ejecucion, planificador, work_request_id="req-1")
    crear(crear_ejecucion, planificador, work_request_id="req-2")

    assert len(ListExecutions(execution_registry).execute()) == 2


def test_una_ejecucion_colgada_en_preparacion_se_avisa_pero_no_se_toca(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
) -> None:
    """Proceso interrumpido: se marca, no se recupera, no se modifica nada."""
    from dataclasses import replace

    ejecucion = crear(crear_ejecucion, planificador)
    colgada = replace(
        ejecucion.record,
        status=ExecutionStatus.PREPARING_WORKSPACE,
        updated_at=datetime.now(UTC) - execution_rules.STALE_PREPARING_AFTER - timedelta(minutes=1),
    )
    execution_registry.update(colgada)

    consultada = GetExecution(execution_registry).execute(ejecucion.record.execution_id.value)

    assert execution_rules.STALE_PREPARING_WARNING in consultada.warnings
    # Sigue exactamente donde estaba: nadie la ha movido.
    assert consultada.record.status is ExecutionStatus.PREPARING_WORKSPACE


def test_una_preparacion_reciente_no_se_marca_como_colgada(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
) -> None:
    from dataclasses import replace

    ejecucion = crear(crear_ejecucion, planificador)
    execution_registry.update(replace(ejecucion.record, status=ExecutionStatus.PREPARING_WORKSPACE))

    consultada = GetExecution(execution_registry).execute(ejecucion.record.execution_id.value)

    assert execution_rules.STALE_PREPARING_WARNING not in consultada.warnings


# --- El registro en disco ---------------------------------------------------


def test_el_registro_tiene_permisos_restrictivos(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest, tmp_path: Path
) -> None:
    crear(crear_ejecucion, planificador)

    directorio = tmp_path / "state" / "executions"
    fichero = next(directorio.glob("*.json"))

    assert stat.S_IMODE(directorio.stat().st_mode) == 0o700
    assert stat.S_IMODE(fichero.stat().st_mode) == 0o600


def test_una_ejecucion_permite_conocer_sus_fases(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest
) -> None:
    """La ejecución no es opaca: se sabe qué fases tiene y en qué orden."""
    ejecucion = crear(crear_ejecucion, planificador)

    fases = ejecucion.record.steps

    assert len(fases) == ejecucion.record.step_count
    assert [f.order for f in fases] == list(range(1, len(fases) + 1))
    assert all(isinstance(f.kind, PlanStepKind) for f in fases)
    # El flujo de AGENTS.md: se prepara, se comprueba, se implementa, se
    # verifica, y termina en revisión humana.
    assert fases[0].kind is PlanStepKind.PREPARE_WORKSPACE
    assert PlanStepKind.SECURITY_PRECHECK in {f.kind for f in fases}
    assert PlanStepKind.IMPLEMENT_CHANGE in {f.kind for f in fases}
    assert PlanStepKind.RUN_VERIFICATIONS in {f.kind for f in fases}
    assert fases[-1].kind is PlanStepKind.HUMAN_REVIEW


def test_el_registro_no_guarda_la_descripcion_ni_rutas(
    crear_ejecucion: CreateExecution, planificador: PlanWorkRequest, tmp_path: Path
) -> None:
    """Ni el texto de la petición, ni el de los pasos, ni rutas absolutas."""
    crear(crear_ejecucion, planificador, description=TAREA_LOW)

    fichero = next((tmp_path / "state" / "executions").glob("*.json"))
    contenido = fichero.read_text(encoding="utf-8")
    datos = json.loads(contenido)

    assert "formulario de facturas" not in contenido
    assert "/opt/" not in contenido
    assert str(tmp_path) not in contenido
    assert "description" not in datos
    assert datos["step_count"] > 0
    assert datos["managed_by"] == "cmg-ai-factory"

    # Las fases sí están, y son exclusivamente orden + código de un conjunto cerrado.
    assert datos["steps"]
    for fase in datos["steps"]:
        assert set(fase) == {"order", "kind"}
        assert fase["kind"] in {k.value for k in PlanStepKind}


@pytest.mark.parametrize(
    "descripcion",
    [
        "Corregir el fichero /opt/cmg-ai-factory/projects/erp/app.py",
        "Usar la clave AKIAIOSFODNN7EXAMPLE en el formulario",
        "Arreglar <script>alert(1)</script> en facturas",
        "Tocar el servidor Dell y la contraseña admin123",
    ],
)
def test_ninguna_descripcion_llega_al_registro(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    tmp_path: Path,
    descripcion: str,
) -> None:
    """Rutas, secretos y texto libre: nada de esto debe acabar en disco.

    Se comprueba palabra a palabra en lugar de con la frase entera: una fuga
    parcial también es una fuga.
    """
    crear(crear_ejecucion, planificador, description=descripcion)

    contenido = next((tmp_path / "state" / "executions").glob("*.json")).read_text(encoding="utf-8")

    for palabra in descripcion.split():
        if len(palabra) > 4:
            assert palabra not in contenido, f"'{palabra}' se ha filtrado al registro"


def test_un_registro_ajeno_se_ignora(
    execution_registry: JsonExecutionRegistry, tmp_path: Path
) -> None:
    """Sin la marca de la fábrica, el registro no es nuestro."""
    directorio = tmp_path / "state" / "executions"
    directorio.mkdir(parents=True)
    (directorio / "exec--ajena--0123456789ab.json").write_text(
        json.dumps({"execution_id": "exec--ajena--0123456789ab"}), encoding="utf-8"
    )

    assert execution_registry.list_all() == ()


def test_un_registro_ilegible_no_rompe_el_listado(
    crear_ejecucion: CreateExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
    tmp_path: Path,
) -> None:
    crear(crear_ejecucion, planificador)
    (tmp_path / "state" / "executions" / "exec--rota--0123456789ab.json").write_text(
        "{ esto no es json", encoding="utf-8"
    )

    assert len(execution_registry.list_all()) == 1


def test_el_registro_sobrevive_a_una_relectura(
    crear_ejecucion: CreateExecution,
    preparar_ejecucion: PrepareExecution,
    planificador: PlanWorkRequest,
    execution_registry: JsonExecutionRegistry,
) -> None:
    """Ida y vuelta completa por disco, con todos los campos opcionales poblados."""
    ejecucion = crear(crear_ejecucion, planificador)
    preparada = preparar_ejecucion.execute(
        ejecucion.record.execution_id.value, prepared_by="test-admin"
    )

    releida = execution_registry.get(ejecucion.record.execution_id)

    assert releida == preparada.record


def _huella_del_repositorio(repo: Path) -> set[tuple[str, int]]:
    """Ficheros versionados y su tamaño, para detectar cualquier escritura."""
    return {
        (p.relative_to(repo).as_posix(), p.stat().st_size)
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
