"""Estado agregado de una ejecución en segundo plano.

No es un registro nuevo: se calcula en el momento de la consulta a partir de las
tres fuentes de verdad que ya existen —`ExecutionRecord`, `AgentRunRecord` y
`Delivery`— para que la interfaz tenga una única fase que mostrar en vez de tener
que combinar tres estados por su cuenta. Nada de lo que hay aquí se persiste.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.entities.agent_run import WorkspaceChanges
from app.domain.ports.git_provider import PullRequest


class RunPhase(StrEnum):
    """Fase visible de una ejecución de principio a fin.

    Vocabulario cerrado: la interfaz mapea cada valor a un texto fijo, así que
    se añaden códigos nuevos pero no se renombran los existentes.
    """

    PENDING = "pending"
    WAITING_APPROVAL = "waiting_approval"
    PREPARING_WORKSPACE = "preparing_workspace"
    RUNNING_AGENT = "running_agent"
    VERIFYING = "verifying"
    COMMITTING = "committing"
    PUBLISHING_BRANCH = "publishing_branch"
    OPENING_PULL_REQUEST = "opening_pull_request"
    # El pipeline está pausado esperando una decisión HUMANA (aprobar la
    # investigación, el diseño o la publicación final). Distinto de
    # WAITING_APPROVAL, que es la aprobación previa a ejecutar nada: aquí el
    # trabajo YA está hecho y espera revisión. Mostrarlo como "completed"
    # escondía que faltaba la persona (incidencia del 2026-08-06).
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"


#: Fases de las que ya no se sale al consultar de nuevo: la ejecución ha llegado
#: a un desenlace final para efectos de seguimiento en la interfaz.
TERMINAL_PHASES: frozenset[RunPhase] = frozenset({RunPhase.COMPLETED, RunPhase.FAILED})


@dataclass(frozen=True, slots=True)
class RunStatus:
    """Vista de seguimiento de una ejecución. Nunca contiene secretos ni rutas."""

    execution_id: str
    phase: RunPhase
    agent_run_id: str | None = None
    agent_run_status: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    exit_code: int | None = None
    changes: WorkspaceChanges | None = None
    pull_request: PullRequest | None = None
    error: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
