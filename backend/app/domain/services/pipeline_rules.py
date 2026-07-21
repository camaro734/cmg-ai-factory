"""Reglas puras del Pipeline (ADR 0014).

Sin E/S, sin subprocesos, sin reloj: qué comando corre el preflight, cómo se
evalúa qa, y cómo se manipulan las fases del registro. Todo lo que decide si el
pipeline puede avanzar vive aquí, para poder probarlo exhaustivamente sin lanzar
un proceso ni hablar con ningún proveedor.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.entities.command_run import CommandOutput
from app.domain.entities.pipeline import (
    PIPELINE_PHASE_ORDER,
    REPAIR_PHASE_ORDER,
    PipelinePhaseName,
    PipelinePhaseResult,
    PipelinePhaseStatus,
    VerificationRecord,
)
from app.domain.entities.project_capabilities import ProjectCapabilities
from app.domain.entities.project_command import CommandName, ProjectCommandSet
from app.domain.services import command_run_rules

#: Comando que corre el preflight, en orden de preferencia. Es un control barato
#: sobre el workspace recién preparado —una copia de la rama principal— que
#: confirma que la cadena de herramientas responde antes de gastar hasta quince
#: minutos en el developer. `lint` es el más rápido; si no está declarado, no hay
#: preflight que hacer y la fase se salta sin bloquear (como `erp`, que no
#: declara ninguno).
PREFLIGHT_PREFERENCE: tuple[CommandName, ...] = (CommandName.LINT, CommandName.TYPECHECK)


def preflight_command(
    commands: ProjectCommandSet, capabilities: ProjectCapabilities
) -> CommandName | None:
    """Comando de preflight para este proyecto, o None si no procede.

    Las mismas tres condiciones que aplica el Command Runner (ADR 0009): el
    proyecto lo declara, no está bloqueado, y tiene la capacidad que exija. Un
    proyecto sin ninguno de los comandos preferidos no bloquea el pipeline: no
    hay preflight que ejecutar.
    """
    for nombre in PREFLIGHT_PREFERENCE:
        if not commands.has(nombre):
            continue
        if command_run_rules.is_blocked(nombre):
            continue
        capacidad = command_run_rules.required_capability(nombre)
        if capacidad is not None and not capabilities.has(capacidad):
            continue
        return nombre
    return None


def qa_passed(verifications: tuple[VerificationRecord, ...]) -> bool:
    """qa evalúa los resultados: pasa si **todas** las verificaciones pasaron.

    Sin verificaciones declaradas, qa pasa por vacuidad: no hay nada que evaluar
    (mismo criterio que la entrega, que no se bloquea si el proyecto no declara
    comandos de verificación).
    """
    return all(v.passed for v in verifications)


def failed_verifications(verifications: tuple[VerificationRecord, ...]) -> tuple[str, ...]:
    """Nombres de las verificaciones que no pasaron, para el detalle de qa."""
    return tuple(v.name for v in verifications if not v.passed)


# --- Manipulación de fases --------------------------------------------------


def initial_phases() -> tuple[PipelinePhaseResult, ...]:
    """Todas las fases en `pending`: el estado con el que nace un pipeline."""
    return tuple(
        PipelinePhaseResult(name=nombre, status=PipelinePhaseStatus.PENDING)
        for nombre in PIPELINE_PHASE_ORDER
    )


def initial_repair_phases() -> tuple[PipelinePhaseResult, ...]:
    """Las cuatro fases de una ronda de corrección en `pending` (ADR 0015)."""
    return tuple(
        PipelinePhaseResult(name=nombre, status=PipelinePhaseStatus.PENDING)
        for nombre in REPAIR_PHASE_ORDER
    )


#: Tope de caracteres del extracto de salida de cada verificación fallida que
#: viaja al prompt de corrección. Acota lo que entra en el prompt sin recortar el
#: mensaje útil del error; la salida ya viene redactada y limitada por
#: `output_safety`, esto solo evita inflar el prompt con un log entero.
MAX_FAILURE_EXCERPT_CHARS = 2_000


def build_failure_digest(failures: tuple[tuple[str, CommandOutput], ...]) -> str:
    """Texto seguro con los fallos de las verificaciones, para el prompt de corrección.

    Recibe, por cada verificación que no pasó, su nombre y su salida **ya
    redactada** (`output_safety`). Compone un bloque legible que el prompt de
    corrección incrusta como datos: qué comando falló y qué escupió. No se
    persiste —viaja solo en el prompt, que tampoco se guarda (ADR 0014)—.
    """
    bloques: list[str] = []
    for nombre, salida in failures:
        partes = [f"### Verificación '{nombre}' — FALLÓ"]
        cuerpo = "\n".join(
            fragmento for fragmento in (salida.stdout.strip(), salida.stderr.strip()) if fragmento
        )
        if cuerpo:
            recortado = cuerpo[:MAX_FAILURE_EXCERPT_CHARS]
            if len(cuerpo) > MAX_FAILURE_EXCERPT_CHARS:
                recortado += "\n… (salida recortada)"
            partes.append(recortado)
        else:
            partes.append("(sin salida legible; revisa la verificación en el workspace)")
        bloques.append("\n".join(partes))
    return "\n\n".join(bloques)


def with_phase(
    phases: tuple[PipelinePhaseResult, ...],
    name: PipelinePhaseName,
    status: PipelinePhaseStatus,
    *,
    detail: str | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> tuple[PipelinePhaseResult, ...]:
    """Devuelve las fases con una de ellas reemplazada. No muta la tupla original.

    Conserva `started_at` de la fase anterior si no se aporta uno nuevo: así se
    puede marcar una fase `running` con su inicio y luego cerrarla sin repetirlo.
    """
    nuevas: list[PipelinePhaseResult] = []
    for fase in phases:
        if fase.name is not name:
            nuevas.append(fase)
            continue
        nuevas.append(
            PipelinePhaseResult(
                name=name,
                status=status,
                detail=detail if detail is not None else fase.detail,
                started_at=started_at if started_at is not None else fase.started_at,
                finished_at=finished_at,
            )
        )
    return tuple(nuevas)


def skip_remaining(
    phases: tuple[PipelinePhaseResult, ...],
    *,
    after: PipelinePhaseName,
) -> tuple[PipelinePhaseResult, ...]:
    """Marca `skipped` las fases posteriores a `after` que sigan pendientes.

    Se usa cuando una fase detiene el pipeline (fallo o veto): las que faltan no
    se intentan, y quedan `skipped` en lugar de `pending`, para que la consulta
    diga con claridad que no se llegaron a ejecutar.
    """
    indice = PIPELINE_PHASE_ORDER.index(after)
    posteriores = set(PIPELINE_PHASE_ORDER[indice + 1 :])
    nuevas: list[PipelinePhaseResult] = []
    for fase in phases:
        if fase.name in posteriores and fase.status is PipelinePhaseStatus.PENDING:
            nuevas.append(PipelinePhaseResult(name=fase.name, status=PipelinePhaseStatus.SKIPPED))
        else:
            nuevas.append(fase)
    return tuple(nuevas)
