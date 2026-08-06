"""Ejecución de una ronda de investigación (ADR 0020), fuera del pipeline.

Primer corte del troceo de `RunPipeline`: este colaborador concentra lo que la
fase de investigación necesita — el investigador, su auditor de seguridad, el
lector de documentación interna y el tope de rondas — y produce un **resultado
puro**: la ronda quedó a la espera de aprobación, vetada por seguridad o
fallida. No toca registros, ni bloqueos, ni transiciones de la ejecución; esa
orquestación sigue siendo del pipeline, que traduce el resultado a persistencia
y estados. Así, "qué pasó en la ronda" se puede razonar y probar sin montar el
monolito entero.

El contrato de seguridad no cambia: el informe pasa SIEMPRE por la auditoría
del agente de Seguridad antes de esperar aprobación, y una auditoría ilegible
falla cerrado (ADR 0020).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum

from app.core.logging import get_logger
from app.domain.entities.pipeline import ResearchPhase, ResearchRound, ResearchStatus
from app.domain.entities.project_metadata import ProjectMetadata
from app.domain.ports.project_docs_reader import ProjectDocsReader
from app.domain.ports.role_agent import (
    ResearchAuditor,
    ResearchInvestigator,
    RoleAgentContext,
    RoleAgentError,
    SecurityVerdict,
)
from app.domain.services import project_briefing, research_safety

logger = get_logger(__name__)

RESEARCH_FAILED = (
    "El investigador no ha producido un informe válido. El pipeline se detiene "
    "sin llegar al developer."
)
RESEARCH_AUDIT_FAILED = (
    "Seguridad no ha podido auditar el informe de investigación: sin auditoría, "
    "el informe no entra al pipeline."
)


class ResearchRoundResultKind(StrEnum):
    AWAITING_APPROVAL = "awaiting_approval"
    VETOED = "vetoed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ResearchRoundResult:
    """Lo que pasó en la ronda, sin efectos: el pipeline decide qué hacer.

    `phase` es el estado final de la fase de investigación que corresponde al
    desenlace (a la espera con la ronda añadida, vetada o fallida). `verdict`
    solo acompaña al veto; `reason` solo al fallo.
    """

    kind: ResearchRoundResultKind
    phase: ResearchPhase
    verdict: SecurityVerdict | None = None
    reason: str | None = None


class ResearchRoundRunner:
    def __init__(
        self,
        investigator: ResearchInvestigator,
        auditor: ResearchAuditor,
        *,
        docs_reader: ProjectDocsReader | None = None,
        max_rounds: int = 0,
    ) -> None:
        self._investigator = investigator
        self._auditor = auditor
        self._docs_reader = docs_reader
        self._max_rounds = max_rounds

    @property
    def max_rounds(self) -> int:
        return self._max_rounds

    async def run_round(
        self,
        context: RoleAgentContext,
        project: ProjectMetadata,
        in_progress: ResearchPhase,
        *,
        feedback: str | None,
        previous_report: str | None,
        execution_id: str,
    ) -> ResearchRoundResult:
        """Genera (o amplía) el informe y lo somete a la auditoría de seguridad.

        `in_progress` es la fase ya marcada `running` (con las rondas previas y
        su inicio); el pipeline la persiste antes de llamar. `execution_id` es
        solo para los avisos del log.
        """
        try:
            informe = await self._investigator.investigate(
                context,
                feedback=feedback,
                previous_report=previous_report,
                project_briefing=project_briefing.build_project_briefing(project),
                internal_docs=self._internal_docs(project, execution_id),
            )
        except RoleAgentError as exc:
            return ResearchRoundResult(
                kind=ResearchRoundResultKind.FAILED,
                phase=_finished(in_progress, ResearchStatus.FAILED),
                reason=str(exc) or RESEARCH_FAILED,
            )

        # Auditoría de seguridad sobre el informe renderizado (fail-closed).
        texto = research_safety.render_report(informe)
        try:
            verdict = await self._auditor.audit_research(replace(context, research_report=texto))
        except RoleAgentError as exc:
            return ResearchRoundResult(
                kind=ResearchRoundResultKind.FAILED,
                phase=_finished(in_progress, ResearchStatus.FAILED),
                reason=f"{RESEARCH_AUDIT_FAILED} ({exc})",
            )

        if verdict.blocks_delivery:
            return ResearchRoundResult(
                kind=ResearchRoundResultKind.VETOED,
                phase=_finished(in_progress, ResearchStatus.VETOED),
                verdict=verdict,
            )

        ronda = ResearchRound(
            round=len(in_progress.rounds) + 1,
            report=informe,
            feedback=feedback,
            created_at=datetime.now(UTC),
        )
        return ResearchRoundResult(
            kind=ResearchRoundResultKind.AWAITING_APPROVAL,
            phase=ResearchPhase(
                status=ResearchStatus.AWAITING_APPROVAL,
                rounds=in_progress.rounds + (ronda,),
                started_at=in_progress.started_at,
            ),
        )

    def _internal_docs(self, project: ProjectMetadata, execution_id: str) -> str | None:
        """Documentación interna del proyecto, si hay lector cableado.

        Solo lectura y acotada por el adaptador. Un fallo al leer no tumba la
        investigación: se sigue sin documentación interna.
        """
        if self._docs_reader is None:
            return None
        try:
            return self._docs_reader.read(project.local_path)
        except OSError:
            logger.warning("investigacion_docs_ilegibles", execution_id=execution_id)
            return None


def _finished(in_progress: ResearchPhase, status: ResearchStatus) -> ResearchPhase:
    return replace(in_progress, status=status, finished_at=datetime.now(UTC))
