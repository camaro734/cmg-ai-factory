"""Reglas puras del Execution Engine: identificadores, huella y transiciones.

Sin ficheros, sin git, sin HTTP. Todo lo que decide si una ejecución puede
avanzar se prueba aquí, de forma exhaustiva.
"""

from __future__ import annotations

import itertools

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.entities.execution import (
    EXECUTION_ID_PATTERN,
    ExecutionId,
    ExecutionStatus,
)
from app.domain.entities.execution_plan import (
    ExecutionPlan,
    PlanStep,
    PlanStepKind,
    RiskLevel,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.services import execution_rules


def paso(
    order: int, description: str, kind: PlanStepKind = PlanStepKind.IMPLEMENT_CHANGE
) -> PlanStep:
    return PlanStep(order=order, description=description, kind=kind)


def plan(**overrides: object) -> ExecutionPlan:
    base: dict[str, object] = {
        "work_request_id": "req-1",
        "project": ProjectKey.ERP,
        "agent": AgentRole.DEVELOPER,
        "provider": "anthropic",
        "model": "claude-sonnet-5",
        "risk": RiskLevel.LOW,
        "steps": (paso(1, "Hacer algo."),),
        "requires_human_approval": False,
        "rationale": ("porque sí",),
    }
    base.update(overrides)
    return ExecutionPlan(**base)  # type: ignore[arg-type]


# --- Identificador ---------------------------------------------------------


def test_el_identificador_es_determinista() -> None:
    assert execution_rules.build_execution_id("req-1") == execution_rules.build_execution_id(
        "req-1"
    )


def test_identificadores_distintos_para_peticiones_distintas() -> None:
    assert execution_rules.build_execution_id("req-1") != execution_rules.build_execution_id(
        "req-2"
    )


@pytest.mark.parametrize(
    "work_request_id",
    [
        "req-1",
        "3f9a1c04-be77-4d2e-9a11-000000000000",
        "MAYUSCULAS",
        "con espacios y símbolos: ../../etc/passwd",
        "___",
        "x" * 300,
    ],
)
def test_el_identificador_siempre_tiene_formato_valido(work_request_id: str) -> None:
    """Incluido el caso de una petición que intente expresar una travesía."""
    identificador = execution_rules.build_execution_id(work_request_id)

    assert EXECUTION_ID_PATTERN.match(identificador.value)
    assert "/" not in identificador.value
    assert ".." not in identificador.value


def test_peticiones_que_comparten_slug_no_colisionan() -> None:
    """El slug es lossy; el hash es lo que desambigua."""
    uno = execution_rules.build_execution_id("req/1")
    otro = execution_rules.build_execution_id("req-1")

    assert uno != otro


def test_la_rama_derivada_es_ai_y_determinista() -> None:
    rama = execution_rules.build_branch("req-1")

    assert rama.value.startswith("ai/")
    assert rama == execution_rules.build_branch("req-1")


@pytest.mark.parametrize(
    "work_request_id",
    ["req-1", "MAYUSCULAS", "con espacios", "../../fuga", "x" * 300, "___"],
)
def test_la_rama_derivada_siempre_es_valida(work_request_id: str) -> None:
    """AiBranch valida en el constructor: si fuera inválida, esto lanzaría."""
    rama = execution_rules.build_branch(work_request_id)

    assert rama.value.startswith("ai/task/")
    assert ".." not in rama.value


# --- Huella del plan -------------------------------------------------------


def test_la_huella_es_estable() -> None:
    assert execution_rules.plan_fingerprint(plan()) == execution_rules.plan_fingerprint(plan())


@pytest.mark.parametrize(
    "cambio",
    [
        {
            "risk": RiskLevel.HIGH,
            "requires_human_approval": True,
            "required_security_measures": ("Revisar el cambio antes de fusionar.",),
        },
        {"project": ProjectKey.TELEMETRY},
        {"agent": AgentRole.REVIEWER},
        {"model": "otro-modelo"},
        {"provider": "otro-proveedor"},
        {"work_request_id": "req-2"},
        {"steps": (paso(1, "Hacer otra cosa."),)},
        {
            "steps": (
                paso(1, "Hacer algo."),
                paso(2, "Y algo más.", PlanStepKind.RUN_VERIFICATIONS),
            )
        },
    ],
)
def test_cualquier_cambio_del_plan_cambia_la_huella(cambio: dict[str, object]) -> None:
    """Si un campo del plan no entrara en la huella, se podría alterar sin que se note."""
    assert execution_rules.plan_fingerprint(plan()) != execution_rules.plan_fingerprint(
        plan(**cambio)
    )


def test_la_huella_no_contiene_la_descripcion() -> None:
    """Es un hash: el texto de los pasos no debe poder leerse en ella."""
    huella = execution_rules.plan_fingerprint(plan(steps=(paso(1, "secreto muy identificable"),)))

    assert "secreto" not in huella
    assert len(huella) == 64


# --- Fases seguras ----------------------------------------------------------


def test_las_fases_conservan_orden_y_codigo() -> None:
    fases = execution_rules.safe_steps(
        plan(
            steps=(
                paso(1, "Preparar.", PlanStepKind.PREPARE_WORKSPACE),
                paso(2, "Probar.", PlanStepKind.RUN_VERIFICATIONS),
            )
        )
    )

    assert [(f.order, f.kind) for f in fases] == [
        (1, PlanStepKind.PREPARE_WORKSPACE),
        (2, PlanStepKind.RUN_VERIFICATIONS),
    ]


def test_las_fases_descartan_el_texto_del_paso() -> None:
    """`safe_steps` es el único camino de un paso a una ejecución: aquí se tira el texto."""
    fases = execution_rules.safe_steps(
        plan(steps=(paso(1, "secreto: /opt/cmg-ai-factory/projects/erp y una clave"),))
    )

    assert not hasattr(fases[0], "description")
    assert "secreto" not in repr(fases)
    assert "/opt/" not in repr(fases)


def test_un_codigo_de_fase_no_puede_ser_texto_libre() -> None:
    """El conjunto es cerrado: no hay forma de colar una cadena arbitraria."""
    with pytest.raises(ValueError):
        PlanStepKind("../../etc/passwd")


def test_el_digest_de_la_descripcion_no_revela_el_texto() -> None:
    digest = execution_rules.description_digest("borrar la base de datos de producción")

    assert "produc" not in digest
    assert len(digest) == execution_rules.HASH_LENGTH


# --- Transiciones ----------------------------------------------------------

TRANSICIONES_PERMITIDAS = {
    (ExecutionStatus.PENDING_APPROVAL, ExecutionStatus.READY),
    (ExecutionStatus.PENDING_APPROVAL, ExecutionStatus.CANCELLED),
    (ExecutionStatus.READY, ExecutionStatus.PREPARING_WORKSPACE),
    (ExecutionStatus.READY, ExecutionStatus.CANCELLED),
    (ExecutionStatus.PREPARING_WORKSPACE, ExecutionStatus.PREPARED),
    (ExecutionStatus.PREPARING_WORKSPACE, ExecutionStatus.FAILED),
    (ExecutionStatus.PREPARED, ExecutionStatus.CANCELLED),
    # Ciclo de vida completo (ADR 0014): `prepared` deja de ser terminal, pero
    # solo hacia el pipeline, que acaba de tres maneras.
    (ExecutionStatus.PREPARED, ExecutionStatus.RUNNING_PIPELINE),
    (ExecutionStatus.RUNNING_PIPELINE, ExecutionStatus.AWAITING_APPROVAL),
    (ExecutionStatus.RUNNING_PIPELINE, ExecutionStatus.SECURITY_VETOED),
    (ExecutionStatus.RUNNING_PIPELINE, ExecutionStatus.FAILED),
    # Fase de diseño aprobable (ADR 0019): el pipeline se pausa esperando a una
    # persona y la máquina vuelve a entrar (aprobar/pedir cambios/saltar).
    (ExecutionStatus.RUNNING_PIPELINE, ExecutionStatus.AWAITING_DESIGN_APPROVAL),
    (ExecutionStatus.AWAITING_DESIGN_APPROVAL, ExecutionStatus.RUNNING_PIPELINE),
    (ExecutionStatus.AWAITING_DESIGN_APPROVAL, ExecutionStatus.FAILED),
    # Fase de investigación aprobable (ADR 0020): misma pausa reanudable que el
    # diseño, al principio del pipeline (aprobar/pedir más/saltar).
    (ExecutionStatus.RUNNING_PIPELINE, ExecutionStatus.AWAITING_RESEARCH_APPROVAL),
    (ExecutionStatus.AWAITING_RESEARCH_APPROVAL, ExecutionStatus.RUNNING_PIPELINE),
    (ExecutionStatus.AWAITING_RESEARCH_APPROVAL, ExecutionStatus.FAILED),
    # Aprobación de un clic y autodespliegue (ADR 0017): un admin aprueba o
    # rechaza, y la fábrica se autodespliega tras una aprobación.
    (ExecutionStatus.AWAITING_APPROVAL, ExecutionStatus.MERGED),
    (ExecutionStatus.AWAITING_APPROVAL, ExecutionStatus.DEPLOYING),
    (ExecutionStatus.AWAITING_APPROVAL, ExecutionStatus.REJECTED),
    (ExecutionStatus.DEPLOYING, ExecutionStatus.DEPLOYED),
    (ExecutionStatus.DEPLOYING, ExecutionStatus.DEPLOY_FAILED),
}


@pytest.mark.parametrize(
    ("origen", "destino"), list(itertools.product(ExecutionStatus, ExecutionStatus))
)
def test_solo_las_transiciones_declaradas_estan_permitidas(
    origen: ExecutionStatus, destino: ExecutionStatus
) -> None:
    """Exhaustivo sobre todas las combinaciones: lo que no está en la tabla, no ocurre."""
    esperado = (origen, destino) in TRANSICIONES_PERMITIDAS

    assert execution_rules.can_transition(origen, destino) is esperado


def test_los_estados_terminales_no_tienen_salida() -> None:
    """`awaiting_approval` deja de ser terminal (ADR 0017): un admin lo aprueba o
    rechaza. Los nuevos desenlaces (merged/rejected/deployed/deploy_failed) sí."""
    for terminal in (
        ExecutionStatus.CANCELLED,
        ExecutionStatus.FAILED,
        ExecutionStatus.SECURITY_VETOED,
        ExecutionStatus.MERGED,
        ExecutionStatus.REJECTED,
        ExecutionStatus.DEPLOYED,
        ExecutionStatus.DEPLOY_FAILED,
    ):
        assert execution_rules.ALLOWED_TRANSITIONS[terminal] == frozenset()


def test_no_se_puede_reintentar_una_ejecucion_fallida_o_cancelada() -> None:
    """Reintentar exige un work_request_id nuevo, no resucitar un estado terminal."""
    for terminal in (ExecutionStatus.FAILED, ExecutionStatus.CANCELLED):
        for destino in ExecutionStatus:
            assert not execution_rules.can_transition(terminal, destino)


def test_prepared_puede_cancelarse_o_arrancar_el_pipeline() -> None:
    assert execution_rules.ALLOWED_TRANSITIONS[ExecutionStatus.PREPARED] == frozenset(
        {ExecutionStatus.CANCELLED, ExecutionStatus.RUNNING_PIPELINE}
    )


def test_el_pipeline_acaba_de_tres_maneras() -> None:
    """Un veto, una espera de fusión, o un fallo. Sin arista de vuelta (ADR 0014).

    Con una tarea visual (ADR 0019) puede además pausarse en
    `awaiting_design_approval`, y con investigación previa (ADR 0020) en
    `awaiting_research_approval`; ambas pausas sí reanudan: por eso son cinco
    destinos.
    """
    assert execution_rules.ALLOWED_TRANSITIONS[ExecutionStatus.RUNNING_PIPELINE] == frozenset(
        {
            ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
            ExecutionStatus.AWAITING_DESIGN_APPROVAL,
            ExecutionStatus.AWAITING_APPROVAL,
            ExecutionStatus.SECURITY_VETOED,
            ExecutionStatus.FAILED,
        }
    )


def test_se_puede_cancelar_desde_todo_estado_previo_a_ejecutar() -> None:
    esperado = frozenset(
        {
            ExecutionStatus.PENDING_APPROVAL,
            ExecutionStatus.READY,
            ExecutionStatus.PREPARED,
        }
    )

    assert esperado == execution_rules.CANCELLABLE_STATUSES


def test_la_tabla_cubre_todos_los_estados() -> None:
    """Un estado nuevo sin transiciones declaradas debe romper la suite."""
    assert set(execution_rules.ALLOWED_TRANSITIONS) == set(ExecutionStatus)


@pytest.mark.parametrize(
    "valor",
    [
        "",
        "exec--x",
        "../../etc/passwd",
        "exec--a--NOHEX1234567",
        "workspace--a--0123456789ab",
        "exec--a--0123456789ab/../fuga",
    ],
)
def test_un_identificador_mal_formado_se_rechaza(valor: str) -> None:
    with pytest.raises(DomainValidationError):
        ExecutionId(valor)
