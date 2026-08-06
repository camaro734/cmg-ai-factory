"""Ejecución de una ronda de diseño (ADR 0019), fuera del pipeline.

Fase 2 del troceo de `RunPipeline`, con la misma plantilla que la
investigación (`pipeline_research.py`): este colaborador concentra lo que la
fase de diseño necesita — el diseñador de mockups y el tope de rondas — y
produce un **resultado puro**: la ronda quedó a la espera de aprobación o
falló. No toca registros, ni bloqueos, ni transiciones; esa orquestación
sigue siendo del pipeline.

El contrato del ADR 0019 no cambia: un mockup ilegible o inseguro es un
`RoleAgentError` que se traduce en fallo del pipeline, nunca en un diseño por
defecto.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum

from app.domain.entities.pipeline import DesignPhase, DesignRound, DesignStatus
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.ports.role_agent import MockupDesigner, RoleAgentContext, RoleAgentError
from app.domain.services import project_briefing

DESIGN_FAILED = (
    "El diseñador no ha producido un mockup válido. El pipeline se detiene sin llegar al developer."
)


class DesignRoundResultKind(StrEnum):
    AWAITING_APPROVAL = "awaiting_approval"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DesignRoundResult:
    """Lo que pasó en la ronda, sin efectos: el pipeline decide qué hacer."""

    kind: DesignRoundResultKind
    phase: DesignPhase
    reason: str | None = None


class DesignRoundRunner:
    def __init__(self, designer: MockupDesigner, *, max_rounds: int = 0) -> None:
        self._designer = designer
        self._max_rounds = max_rounds

    @property
    def max_rounds(self) -> int:
        return self._max_rounds

    async def run_round(
        self,
        context: RoleAgentContext,
        project: ProjectMetadata,
        in_progress: DesignPhase,
        *,
        feedback: str | None,
        previous_html: str | None,
    ) -> DesignRoundResult:
        """Genera (o itera) el mockup.

        `in_progress` es la fase ya marcada `running` (con las rondas previas y
        su inicio); el pipeline la persiste antes de llamar. El informe de
        investigación aprobado, si lo hay, viaja ya dentro de `context`.
        """
        try:
            mockup = await self._designer.design(
                context,
                feedback=feedback,
                previous_html=previous_html,
                project_briefing=project_briefing.build_project_briefing(project),
            )
        except RoleAgentError as exc:
            # El motivo fino (qué rechazó el mockup) viaja en el error del
            # agente: se conserva como razón para que la fase fallida sea
            # diagnosticable sin volver a reproducirla.
            return DesignRoundResult(
                kind=DesignRoundResultKind.FAILED,
                phase=replace(
                    in_progress, status=DesignStatus.FAILED, finished_at=datetime.now(UTC)
                ),
                reason=str(exc) or DESIGN_FAILED,
            )

        ronda = DesignRound(
            round=len(in_progress.rounds) + 1,
            mockup_html=mockup.html,
            notes=mockup.notes,
            feedback=feedback,
            created_at=datetime.now(UTC),
        )
        return DesignRoundResult(
            kind=DesignRoundResultKind.AWAITING_APPROVAL,
            phase=DesignPhase(
                status=DesignStatus.AWAITING_APPROVAL,
                rounds=in_progress.rounds + (ronda,),
                started_at=in_progress.started_at,
            ),
        )
