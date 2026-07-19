"""Reglas puras de la Entrega (Delivery).

Sin E/S, sin subprocesos, sin reloj: gating de aprobación, elegibilidad de la
ejecución de agente y construcción determinista de los textos (mensaje de
commit, título y cuerpo del Pull Request).

Todo lo que decide si una entrega puede empezar, y qué texto lleva, vive aquí
para poder probarlo exhaustivamente sin lanzar git ni hablar con ninguna forja.

**Ni el mensaje de commit ni el Pull Request incrustan una sola palabra escrita
por quien pidió la tarea.** Se construyen a partir del `execution_id` —un slug
seguro por construcción—, de las fases del plan (códigos de un conjunto cerrado)
y de recuentos. Así el texto que acaba en el historial de git y en la forja no
puede filtrar la descripción de la petición ni una ruta.
"""

from __future__ import annotations

from app.domain.entities.agent_run import AgentRunRecord, AgentRunStatus
from app.domain.entities.execution import ExecutionRecord
from app.domain.entities.execution_plan import RiskLevel

#: Riesgos que exigen aprobación humana **antes** de abrir el Pull Request. Un
#: plan `blocked` no llega nunca a ser ejecución, pero se incluye para que la
#: regla diga exactamente lo que pide la tarea y no dependa de esa otra barrera.
RISK_REQUIRING_APPROVAL: frozenset[RiskLevel] = frozenset(
    {RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.BLOCKED}
)

APPROVAL_REQUIRED_MESSAGE = (
    "La entrega de una ejecución de riesgo medio o alto exige aprobación humana "
    "previa. Un administrador debe aprobar la ejecución antes de abrir el Pull "
    "Request."
)

NO_ELIGIBLE_RUN_MESSAGE = (
    "No hay una ejecución de agente que terminara correctamente y dejara cambios "
    "en el workspace. No se entrega nada: no se hace commit, ni push, ni se abre "
    "ningún Pull Request."
)


def requires_prior_approval(risk: RiskLevel) -> bool:
    """True si el riesgo exige aprobación humana antes de abrir el Pull Request."""
    return risk in RISK_REQUIRING_APPROVAL


def approval_satisfied(execution: ExecutionRecord) -> bool:
    """True si la entrega puede abrir el Pull Request según el gating de aprobación.

    Para riesgo bajo no hace falta aprobación previa a la entrega. Para el resto,
    la ejecución tiene que haber sido aprobada por una persona: `approved_by` lo
    fija el endpoint de aprobación a partir de la credencial, nunca el cliente.
    """
    if not requires_prior_approval(execution.risk):
        return True
    return execution.approved_by is not None


def is_deliverable_run(run: AgentRunRecord, execution_id: str) -> bool:
    """True si esta ejecución de agente da pie a una entrega.

    Tres condiciones, todas necesarias: es de esta ejecución, terminó
    `succeeded`, y dejó al menos un cambio. Un agente que no tocó nada no tiene
    nada que entregar; uno que falló o venció el plazo, tampoco.
    """
    if run.execution_id != execution_id:
        return False
    if run.status is not AgentRunStatus.SUCCEEDED:
        return False
    return run.changes is not None and not run.changes.is_empty


def latest_deliverable_run(
    runs: tuple[AgentRunRecord, ...], execution_id: str
) -> AgentRunRecord | None:
    """La ejecución de agente entregable más reciente de una ejecución, o None.

    "Más reciente" por `started_at`: si se relanzó un agente sobre el mismo
    workspace, se entrega lo que corresponde al último intento con éxito.
    """
    candidatos = [run for run in runs if is_deliverable_run(run, execution_id)]
    if not candidatos:
        return None
    return max(candidatos, key=lambda run: run.started_at)


def _phase_summary(execution: ExecutionRecord) -> str:
    """Lista de códigos de fase del plan, separados por coma. Nunca texto libre."""
    return ", ".join(step.kind.value for step in execution.steps)


def build_commit_message(execution: ExecutionRecord) -> str:
    """Mensaje de commit determinista. **Sin una sola palabra del usuario.**

    Se compone del `execution_id` (un slug seguro) y de los códigos de fase del
    plan. No lleva la descripción de la tarea, ni rutas, ni el diff.
    """
    titulo = f"chore(ai): aplicar cambios de la ejecución {execution.execution_id.value}"
    cuerpo = (
        f"Proyecto: {execution.project_key.value}\n"
        f"Rama: {execution.branch.value}\n"
        f"Fases del plan: {_phase_summary(execution)}\n\n"
        "Cambios generados automáticamente por un agente de CMG AI Factory. "
        "Pendiente de revisión humana: este commit no fusiona nada."
    )
    return f"{titulo}\n\n{cuerpo}"


def build_pull_request_title(execution: ExecutionRecord) -> str:
    """Título del Pull Request, derivado del `execution_id`. Sin texto del usuario."""
    return f"[AI] Cambios de la ejecución {execution.execution_id.value}"


def build_pull_request_body(execution: ExecutionRecord, run: AgentRunRecord) -> str:
    """Cuerpo del Pull Request. Determinista, con recuentos y códigos de fase.

    Incluye cuánto cambió el agente —recuentos, nunca el diff ni rutas
    absolutas— para que quien revise sepa el tamaño de un vistazo. No lleva la
    descripción de la tarea ni el prompt.
    """
    cambios = run.changes
    resumen_cambios = (
        "sin datos de cambios"
        if cambios is None
        else (
            f"{cambios.files_modified} modificados, {cambios.files_created} creados, "
            f"{cambios.files_deleted} eliminados; "
            f"+{cambios.lines_added} / -{cambios.lines_removed} líneas"
        )
    )
    return (
        f"Pull Request abierto automáticamente por CMG AI Factory.\n\n"
        f"- Ejecución: `{execution.execution_id.value}`\n"
        f"- Proyecto: `{execution.project_key.value}`\n"
        f"- Riesgo: `{execution.risk.value}`\n"
        f"- Rama: `{execution.branch.value}` → `{execution.branch.value}`\n"
        f"- Fases del plan: {_phase_summary(execution)}\n"
        f"- Cambios del agente: {resumen_cambios}\n\n"
        "**No fusionar automáticamente.** Requiere revisión y aprobación humana "
        "(AGENTS.md)."
    )
