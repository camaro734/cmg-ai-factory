"""Reglas puras del Execution Engine.

Sin E/S, sin subprocesos, sin reloj: identificadores, huella del plan, rama
derivada y tabla de transiciones. Todo lo que decide si una ejecución puede
avanzar vive aquí, para poder probarlo exhaustivamente sin crear un fichero.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta

from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import ExecutionPlan

# Longitud del hash incrustado en identificadores y digests. No es un secreto.
HASH_LENGTH = 12

MAX_SLUG_LENGTH = 32

#: Transiciones permitidas. Lo que no está aquí, no ocurre.
#:
#: Sin aristas de vuelta: `failed` no vuelve a `ready` y `cancelled` no vuelve a
#: nada. Reintentar exige un `work_request_id` nuevo y un plan nuevo, para que
#: un reintento sea siempre una decisión explícita y quede registrado aparte.
ALLOWED_TRANSITIONS: dict[ExecutionStatus, frozenset[ExecutionStatus]] = {
    ExecutionStatus.PENDING_APPROVAL: frozenset({ExecutionStatus.READY, ExecutionStatus.CANCELLED}),
    ExecutionStatus.READY: frozenset(
        {ExecutionStatus.PREPARING_WORKSPACE, ExecutionStatus.CANCELLED}
    ),
    ExecutionStatus.PREPARING_WORKSPACE: frozenset(
        {ExecutionStatus.PREPARED, ExecutionStatus.FAILED}
    ),
    # Cancelar una ejecución preparada NO elimina el workspace ni la rama: eso
    # es una decisión de admin, con sus propias validaciones (ADR 0007). Y ahora
    # también puede arrancar el pipeline del ciclo de vida completo (ADR 0014).
    ExecutionStatus.PREPARED: frozenset(
        {ExecutionStatus.CANCELLED, ExecutionStatus.RUNNING_PIPELINE}
    ),
    # El pipeline solo puede acabar de tres maneras (ADR 0014): entrega lista y a
    # la espera de que una persona fusione el Pull Request (`awaiting_approval`),
    # detenido por un veto de seguridad (`security_vetoed`), o fallado. No hay
    # arista de vuelta: reintentar exige un `work_request_id` nuevo. Con una tarea
    # visual (ADR 0019) puede además detenerse en la aprobación del diseño.
    ExecutionStatus.RUNNING_PIPELINE: frozenset(
        {
            ExecutionStatus.AWAITING_RESEARCH_APPROVAL,
            ExecutionStatus.AWAITING_DESIGN_APPROVAL,
            ExecutionStatus.AWAITING_APPROVAL,
            ExecutionStatus.SECURITY_VETOED,
            ExecutionStatus.FAILED,
        }
    ),
    # Pausa de la fase de investigación (ADR 0020): la persona aprueba, pide más
    # o salta —los tres reanudan el pipeline (`running_pipeline`)—, o una
    # interrupción la deja en `failed`. Un veto de seguridad sobre el informe
    # ocurre siempre con el pipeline corriendo, así que sale de `running_pipeline`.
    ExecutionStatus.AWAITING_RESEARCH_APPROVAL: frozenset(
        {
            ExecutionStatus.RUNNING_PIPELINE,
            ExecutionStatus.FAILED,
        }
    ),
    # Pausa de la fase de diseño (ADR 0019): la persona aprueba, pide cambios o
    # salta —los tres reanudan el pipeline (`running_pipeline`)—, o un error del
    # diseñador la deja en `failed`. A diferencia de `awaiting_approval`, la
    # máquina sí vuelve a entrar: es una pausa, no un final.
    ExecutionStatus.AWAITING_DESIGN_APPROVAL: frozenset(
        {
            ExecutionStatus.RUNNING_PIPELINE,
            ExecutionStatus.FAILED,
        }
    ),
    # La ÚNICA intervención humana entre aprobar el plan y producción (ADR 0017):
    # un administrador aprueba (fusiona → `merged`, y si es la fábrica encadena
    # `deploying`) o rechaza (`rejected`). La máquina no sale sola de aquí.
    ExecutionStatus.AWAITING_APPROVAL: frozenset(
        {
            ExecutionStatus.MERGED,
            ExecutionStatus.DEPLOYING,
            ExecutionStatus.REJECTED,
        }
    ),
    # Autodespliegue de la fábrica (ADR 0017): acaba sano o revertido.
    ExecutionStatus.DEPLOYING: frozenset({ExecutionStatus.DEPLOYED, ExecutionStatus.DEPLOY_FAILED}),
    ExecutionStatus.MERGED: frozenset(),
    ExecutionStatus.REJECTED: frozenset(),
    ExecutionStatus.DEPLOYED: frozenset(),
    ExecutionStatus.DEPLOY_FAILED: frozenset(),
    ExecutionStatus.SECURITY_VETOED: frozenset(),
    ExecutionStatus.CANCELLED: frozenset(),
    ExecutionStatus.FAILED: frozenset(),
}

#: Estados desde los que se puede cancelar. Ninguno de ellos ha modificado
#: código: `prepared` solo ha creado una rama y un worktree vacíos.
CANCELLABLE_STATUSES: frozenset[ExecutionStatus] = frozenset(
    status
    for status, destinos in ALLOWED_TRANSITIONS.items()
    if ExecutionStatus.CANCELLED in destinos
)


def can_transition(origen: ExecutionStatus, destino: ExecutionStatus) -> bool:
    return destino in ALLOWED_TRANSITIONS[origen]


def _slug(value: str) -> str:
    """Parte legible de un identificador: minúsculas, dígitos y guiones."""
    limpio = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    recortado = limpio[:MAX_SLUG_LENGTH].strip("-")
    # Un identificador sin un solo carácter alfanumérico es improbable, pero el
    # resultado no debe depender de ello.
    return recortado or "execution"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def build_execution_id(work_request_id: str) -> ExecutionId:
    """Identificador determinista, función **solo** del `work_request_id`.

    Deliberadamente no incluye el proyecto: si lo incluyera, dos peticiones con
    el mismo `work_request_id` y descripciones que resolvieran a proyectos
    distintos producirían identificadores distintos, y se podrían registrar dos
    ejecuciones para la misma petición. La unicidad del identificador **es** la
    defensa contra duplicados.
    """
    return ExecutionId(f"exec--{_slug(work_request_id)}--{_digest(work_request_id)}")


def build_branch(work_request_id: str) -> AiBranch:
    """Rama de trabajo derivada de la petición. Siempre `ai/*`, determinista."""
    return AiBranch(f"ai/task/{_slug(work_request_id)}-{_digest(work_request_id)}")


def safe_steps(plan: ExecutionPlan) -> tuple[ExecutionStep, ...]:
    """Convierte los pasos del plan en fases seguras de persistir.

    **Aquí se tira el texto.** Es el único punto por el que los pasos de un plan
    entran en una ejecución, así que la descripción del usuario no tiene otra
    vía para llegar al registro ni a la API.
    """
    return tuple(ExecutionStep(order=step.order, kind=step.kind) for step in plan.steps)


def description_digest(description: str) -> str:
    """Huella de la descripción, para correlacionar sin almacenar el texto."""
    return _digest(description.strip())


def plan_fingerprint(plan: ExecutionPlan) -> str:
    """Huella del plan completo, pasos incluidos.

    El cliente calcula la suya sobre el plan que recibió del Orchestrator; el
    servidor calcula la suya sobre el plan que **acaba de recalcular**. Si no
    coinciden, el cliente está intentando ejecutar algo distinto de lo que vio,
    y la ejecución no se crea.

    La receta se fija aquí y se documenta en el ADR 0008: cambiarla invalida las
    huellas de los clientes, así que es un cambio con versión.
    """
    campos = (
        plan.work_request_id,
        plan.project.value,
        plan.agent.value,
        plan.provider,
        plan.model,
        plan.risk.value,
        "1" if plan.requires_human_approval else "0",
        str(len(plan.steps)),
        *(f"{step.order}:{step.description}" for step in plan.steps),
        plan.unblock_condition or "",
    )
    return hashlib.sha256("\n".join(campos).encode("utf-8")).hexdigest()


# --- Avisos ----------------------------------------------------------------
#
# Se calculan aquí, y no en cada caso de uso, para que una ejecución diga lo
# mismo se acabe de crear o se esté consultando una semana después.

#: Preparar un workspace es crear un worktree local: son segundos. Quince
#: minutos es holgado de sobra, y solo sirve para marcar lo que se quedó colgado.
STALE_PREPARING_AFTER = timedelta(minutes=15)

STALE_PREPARING_WARNING = (
    "La ejecución lleva demasiado tiempo en 'preparing_workspace'. "
    "Probablemente el proceso se interrumpió. No se recupera automáticamente: "
    "revísala y comprueba si quedó un workspace a medio crear."
)

PENDING_APPROVAL_WARNING = (
    "La ejecución está pendiente de aprobación humana y no puede prepararse "
    "hasta que un administrador la apruebe."
)

WORKSPACE_PRESERVED_WARNING = (
    "La ejecución tenía un workspace preparado. El worktree y la rama se "
    "conservan: no se ha eliminado nada. Elimínalos explícitamente si ya no "
    "hacen falta."
)


def warnings_for(record: ExecutionRecord, now: datetime) -> tuple[str, ...]:
    """Avisos de una ejecución en un instante dado. Sin efectos: solo informa."""
    avisos: list[str] = []

    if record.status is ExecutionStatus.PENDING_APPROVAL:
        avisos.append(PENDING_APPROVAL_WARNING)

    if (
        record.status is ExecutionStatus.PREPARING_WORKSPACE
        and now - record.updated_at > STALE_PREPARING_AFTER
    ):
        avisos.append(STALE_PREPARING_WARNING)

    # Cancelar nunca borra el workspace: si quedó uno, hay que decirlo.
    if record.status is ExecutionStatus.CANCELLED and record.workspace_id is not None:
        avisos.append(WORKSPACE_PRESERVED_WARNING)

    return tuple(avisos)
