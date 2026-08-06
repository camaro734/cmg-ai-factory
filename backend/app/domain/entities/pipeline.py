"""Entidades del Pipeline: el ciclo de vida completo de una ejecución (ADR 0014).

Un *pipeline* encadena, sobre una ejecución ya preparada, las fases del flujo
obligatorio de `AGENTS.md`: preparar → preflight → developer → seguridad →
verificaciones → qa → revisor → entrega, y termina en `awaiting_approval`. Cada
fase deja aquí su resultado (estado y marcas de tiempo); la **salida tipada** de
cada fase vive en los campos de nivel superior del `PipelineRun`, con la misma
forma que la entrega guarda sus fases minimalistas y sus `command_results`
aparte (ver `domain/entities/delivery.py`).

Lo que este registro **no** contiene, a propósito, igual que el resto de la
plataforma: la descripción de la petición, el prompt, rutas absolutas ni la
salida cruda de ningún proceso. El diff no se guarda; sí un recuento de cambios
(`WorkspaceChanges`, cuyas rutas son relativas por invariante) y el informe del
revisor **ya redactado** (`output_safety`, ver ADR 0013).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.entities.agent_run import WorkspaceChanges
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.ports.git_provider import PullRequest
from app.domain.ports.role_agent import ResearchReport


class PipelinePhaseName(StrEnum):
    """Fases del ciclo de vida completo, en orden. Conjunto cerrado.

    Los valores son contrato: se leen desde registros ya guardados, así que se
    añaden códigos nuevos pero **no se renombran los existentes** (ADR 0014).
    """

    PREPARE_WORKSPACE = "prepare_workspace"
    PREFLIGHT = "preflight"
    DEVELOPER = "developer"
    SECURITY = "security"
    VERIFICATIONS = "verifications"
    QA = "qa"
    REVIEWER = "reviewer"
    DELIVERY = "delivery"


#: Orden canónico de las fases. El registro guarda **todas**, y una invariante
#: de `PipelineRun` exige que estén todas y en este orden: así una consulta
#: siempre puede decir en qué fase quedó la ejecución, aunque no llegara al final.
PIPELINE_PHASE_ORDER: tuple[PipelinePhaseName, ...] = (
    PipelinePhaseName.PREPARE_WORKSPACE,
    PipelinePhaseName.PREFLIGHT,
    PipelinePhaseName.DEVELOPER,
    PipelinePhaseName.SECURITY,
    PipelinePhaseName.VERIFICATIONS,
    PipelinePhaseName.QA,
    PipelinePhaseName.REVIEWER,
    PipelinePhaseName.DELIVERY,
)


#: Fases que re-ejecuta una **ronda de corrección** (ADR 0015), en orden. No se
#: prepara el workspace de nuevo (ya está preparado), no hay preflight (ya se
#: hizo), y revisor/entrega solo corren una vez, al final, cuando el bucle logra
#: el verde: por eso una corrección solo repite developer → seguridad →
#: verificaciones → qa.
REPAIR_PHASE_ORDER: tuple[PipelinePhaseName, ...] = (
    PipelinePhaseName.DEVELOPER,
    PipelinePhaseName.SECURITY,
    PipelinePhaseName.VERIFICATIONS,
    PipelinePhaseName.QA,
)


class PipelinePhaseStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    # Estado propio de la fase de seguridad: un veto no es un fallo del sistema,
    # es una decisión vinculante que detiene el pipeline (ADR 0013).
    VETOED = "vetoed"


class PipelineStatus(StrEnum):
    """Estado global del pipeline. Refleja el de la ejecución que lo lleva.

    - `running`: alguna fase está en curso.
    - `awaiting_research_approval`: en una tarea con "Investigar antes", el
      informe de investigación está listo y espera a una persona (aprobar /
      pedir más / saltar, ADR 0020). NO es terminal.
    - `awaiting_design_approval`: en una tarea visual, el mockup está listo y
      espera a una persona (aprobar / pedir cambios / saltar, ADR 0019). NO es
      terminal: la máquina vuelve a entrar por decisión humana.
    - `awaiting_approval`: terminó bien; el Pull Request espera a una persona.
    - `security_vetoed`: seguridad vetó; se detuvo con hallazgos persistidos.
    - `failed`: una fase falló, venció el plazo del developer, o se interrumpió.
    """

    RUNNING = "running"
    AWAITING_RESEARCH_APPROVAL = "awaiting_research_approval"
    AWAITING_DESIGN_APPROVAL = "awaiting_design_approval"
    AWAITING_APPROVAL = "awaiting_approval"
    SECURITY_VETOED = "security_vetoed"
    FAILED = "failed"


TERMINAL_PIPELINE_STATUSES: frozenset[PipelineStatus] = frozenset(
    {
        PipelineStatus.AWAITING_APPROVAL,
        PipelineStatus.SECURITY_VETOED,
        PipelineStatus.FAILED,
    }
)


class ResearchStatus(StrEnum):
    """Estado de la fase de investigación (ADR 0020).

    - `running`: el investigador está generando o ampliando el informe.
    - `awaiting_approval`: hay un informe y espera la decisión de una persona.
    - `approved`: una persona aprobó el informe de la ronda `approved_round`.
    - `skipped`: una persona decidió continuar sin informe.
    - `vetoed`: el agente de Seguridad vetó el informe (inyección o fuentes
      inapropiadas); el pipeline se detuvo como con cualquier otro veto.
    - `failed`: el investigador no produjo un informe válido; el pipeline falló.
    """

    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    SKIPPED = "skipped"
    VETOED = "vetoed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ResearchRound:
    """Una ronda de la fase de investigación: el informe y lo que lo originó.

    `report` viene ya saneado por `research_safety` (contenido externo sin HTML
    activo, acotado por fuente, con sus URLs registradas) y auditado por el
    agente de Seguridad antes de esperar aprobación. `feedback` es el "pedir
    más" de la persona que originó esta ronda (`None` en la inicial).
    """

    round: int
    report: ResearchReport
    feedback: str | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.round < 1:
            raise DomainValidationError("Una ronda de investigación se numera desde 1.")


@dataclass(frozen=True, slots=True)
class ResearchPhase:
    """La fase de investigación de una tarea, con sus rondas (ADR 0020).

    Vive en un campo propio del `PipelineRun`, fuera de `PIPELINE_PHASE_ORDER`,
    por el mismo criterio que la fase de diseño (ADR 0019): el orden canónico de
    las ocho fases del ADR 0014 queda intacto y un registro anterior se sigue
    leyendo sin cambios. `approved_round` apunta a la ronda aprobada; `None`
    mientras se espera, si se saltó, si se vetó o si falló.
    """

    status: ResearchStatus
    rounds: tuple[ResearchRound, ...] = ()
    approved_round: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def __post_init__(self) -> None:
        if tuple(r.round for r in self.rounds) != tuple(range(1, len(self.rounds) + 1)):
            raise DomainValidationError(
                "Las rondas de investigación deben numerarse consecutivamente desde 1."
            )
        if self.status is ResearchStatus.AWAITING_APPROVAL and not self.rounds:
            raise DomainValidationError(
                "Esperar aprobación de investigación exige al menos un informe."
            )
        if self.status is ResearchStatus.APPROVED:
            if not self.rounds:
                raise DomainValidationError("Una investigación aprobada exige al menos un informe.")
            if self.approved_round is None or not (1 <= self.approved_round <= len(self.rounds)):
                raise DomainValidationError(
                    "Una investigación aprobada debe apuntar a una de sus rondas."
                )
        elif self.approved_round is not None:
            raise DomainValidationError(
                "Solo una investigación aprobada puede registrar la ronda aprobada."
            )

    @property
    def current_round(self) -> ResearchRound | None:
        """La última ronda generada, o `None` si aún no hay ninguna."""
        return self.rounds[-1] if self.rounds else None


class DesignStatus(StrEnum):
    """Estado de la fase de diseño (ADR 0019).

    - `running`: el diseñador está generando o iterando el mockup.
    - `awaiting_approval`: hay un mockup y espera la decisión de una persona.
    - `approved`: una persona aprobó el mockup de la ronda `approved_round`.
    - `skipped`: una persona decidió continuar sin mockup.
    - `failed`: el diseñador no produjo un mockup válido; el pipeline falló.
    """

    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DesignRound:
    """Una ronda de la fase de diseño: el mockup generado y lo que lo originó.

    `mockup_html` viene ya validado por `mockup_safety` (sin `<script>`, sin
    manejadores `on*`, sin recursos externos): es seguro de persistir y de
    renderizar en un iframe sandbox. `feedback` es la petición de cambios de la
    persona que originó esta ronda (`None` en la ronda inicial). Se numera desde 1.
    """

    round: int
    mockup_html: str
    notes: str
    feedback: str | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.round < 1:
            raise DomainValidationError("Una ronda de diseño se numera desde 1.")
        if not self.mockup_html.strip():
            raise DomainValidationError("Una ronda de diseño necesita un mockup HTML.")
        if not self.notes.strip():
            raise DomainValidationError("Una ronda de diseño necesita una nota de diseño.")


@dataclass(frozen=True, slots=True)
class DesignPhase:
    """La fase de diseño de una tarea visual, con sus rondas (ADR 0019).

    Vive en un campo propio del `PipelineRun`, fuera de `PIPELINE_PHASE_ORDER`,
    para no tocar la invariante de las ocho fases del ADR 0014. `approved_round`
    apunta a la ronda que una persona aprobó; es `None` mientras se espera, si se
    saltó o si falló.
    """

    status: DesignStatus
    rounds: tuple[DesignRound, ...] = ()
    approved_round: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def __post_init__(self) -> None:
        if tuple(r.round for r in self.rounds) != tuple(range(1, len(self.rounds) + 1)):
            raise DomainValidationError(
                "Las rondas de diseño deben numerarse consecutivamente desde 1."
            )
        # `running` puede no tener rondas todavía (aún generando la primera);
        # `awaiting_approval` siempre tiene al menos una.
        if self.status is DesignStatus.AWAITING_APPROVAL and not self.rounds:
            raise DomainValidationError("Esperar aprobación de diseño exige al menos un mockup.")
        if self.status is DesignStatus.APPROVED:
            if not self.rounds:
                raise DomainValidationError("Un diseño aprobado exige al menos un mockup.")
            if self.approved_round is None or not (1 <= self.approved_round <= len(self.rounds)):
                raise DomainValidationError("Un diseño aprobado debe apuntar a una de sus rondas.")
        elif self.approved_round is not None:
            raise DomainValidationError(
                "Solo un diseño aprobado puede registrar la ronda aprobada."
            )

    @property
    def current_round(self) -> DesignRound | None:
        """La última ronda generada, o `None` si aún no hay ninguna."""
        return self.rounds[-1] if self.rounds else None


@dataclass(frozen=True, slots=True)
class PipelinePhaseResult:
    """Resultado minimalista de una fase: estado, detalle seguro y marcas de tiempo.

    `detail` es siempre un mensaje **escrito por nosotros** (nunca la salida cruda
    de un proceso ni el diff): seguro de mostrar. La salida tipada de la fase vive
    en los campos de nivel superior del `PipelineRun`.
    """

    name: PipelinePhaseName
    status: PipelinePhaseStatus
    detail: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.detail is not None and not self.detail.strip():
            raise DomainValidationError("El detalle de una fase, si existe, no puede estar vacío.")

    @property
    def succeeded(self) -> bool:
        return self.status is PipelinePhaseStatus.SUCCEEDED

    @property
    def is_terminal_failure(self) -> bool:
        """Si esta fase detuvo el pipeline (fallo o veto)."""
        return self.status in (PipelinePhaseStatus.FAILED, PipelinePhaseStatus.VETOED)


@dataclass(frozen=True, slots=True)
class SecurityFindingRecord:
    """Un hallazgo de seguridad, ya seguro de persistir y mostrar.

    `kind` es el valor de `SecurityFindingKind` (un conjunto cerrado) y `detail`
    ya viene redactado por el agente de seguridad (ver `role_agent_rules`).
    """

    kind: str
    detail: str

    def __post_init__(self) -> None:
        if not self.kind.strip():
            raise DomainValidationError("Un hallazgo de seguridad necesita un tipo.")
        if not self.detail.strip():
            raise DomainValidationError("Un hallazgo de seguridad necesita una explicación.")


@dataclass(frozen=True, slots=True)
class SecurityOutcome:
    """El veredicto de seguridad, tal y como se persiste. `decision` es approve/veto."""

    decision: str
    findings: tuple[SecurityFindingRecord, ...] = ()

    def __post_init__(self) -> None:
        if not self.decision.strip():
            raise DomainValidationError("El veredicto de seguridad necesita una decisión.")

    @property
    def vetoed(self) -> bool:
        return self.decision == "veto"


@dataclass(frozen=True, slots=True)
class VerificationRecord:
    """Resultado de una verificación del catálogo (lint, typecheck, test, build).

    `name` es el valor de `CommandName`; `status` el de `CommandRunStatus`. No
    lleva la salida cruda: solo si pasó y con qué código, que es lo que qa
    necesita evaluar.
    """

    name: str
    status: str
    exit_code: int | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise DomainValidationError("Una verificación necesita el nombre del comando.")
        if not self.status.strip():
            raise DomainValidationError("Una verificación necesita un estado.")

    @property
    def passed(self) -> bool:
        return self.status == "succeeded"


@dataclass(frozen=True, slots=True)
class ReportArtifact:
    """El informe del revisor: markdown ya redactado y su ruta relativa en reports/.

    `path` es **relativo** (el nombre del fichero dentro del directorio de
    informes), nunca absoluto: no revela nada de la máquina.
    """

    path: str
    markdown: str

    def __post_init__(self) -> None:
        if not self.path.strip():
            raise DomainValidationError("El informe necesita una ruta relativa.")
        if self.path.startswith("/") or ".." in self.path.split("/"):
            raise DomainValidationError("La ruta del informe debe ser relativa y sin travesías.")
        if not self.markdown.strip():
            raise DomainValidationError("El informe del revisor no puede estar vacío.")


@dataclass(frozen=True, slots=True)
class RepairRound:
    """Una ronda de corrección automática del pipeline (ADR 0015).

    Se numera desde 1. Re-ejecuta developer → seguridad → verificaciones → qa
    sobre el **mismo** workspace, con un prompt que suma a la tarea original los
    fallos concretos de la ronda anterior, y guarda sus propias fases y su salida
    tipada —igual que la ronda inicial guarda las suyas en el nivel superior del
    `PipelineRun`—. La salida cruda de los procesos **no** se guarda aquí (viaja
    solo en el prompt, ya redactada): el registro conserva el estado de cada
    verificación, no su salida.
    """

    attempt: int
    phases: tuple[PipelinePhaseResult, ...]
    developer_agent_run_id: str | None = None
    security: SecurityOutcome | None = None
    verifications: tuple[VerificationRecord, ...] = ()
    changes: WorkspaceChanges | None = None

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise DomainValidationError("Una ronda de corrección se numera desde 1.")
        if tuple(p.name for p in self.phases) != REPAIR_PHASE_ORDER:
            raise DomainValidationError(
                "Una ronda de corrección debe registrar sus cuatro fases, en su orden canónico."
            )

    def phase(self, name: PipelinePhaseName) -> PipelinePhaseResult:
        """La fase pedida de esta ronda. Siempre existe: las cuatro se guardan."""
        return next(p for p in self.phases if p.name == name)

    @property
    def passed(self) -> bool:
        """True si esta ronda logró el verde: su qa pasó."""
        return self.phase(PipelinePhaseName.QA).status is PipelinePhaseStatus.SUCCEEDED


@dataclass(frozen=True, slots=True)
class PipelineRun:
    """Lo que la fábrica guarda de un ciclo de vida completo. Uno por ejecución.

    Evoluciona in situ: nace con todas las fases en `pending` y `status=running`,
    y se va actualizando fase a fase. `updated_at` marca la última escritura, para
    que la reconciliación tras un reinicio pueda distinguir lo que quedó a medias.
    """

    execution_id: str
    project_key: ProjectKey
    branch: str
    status: PipelineStatus
    phases: tuple[PipelinePhaseResult, ...]
    started_at: datetime
    updated_at: datetime
    requested_by: str
    finished_at: datetime | None = None
    security: SecurityOutcome | None = None
    verifications: tuple[VerificationRecord, ...] = ()
    developer_agent_run_id: str | None = None
    changes: WorkspaceChanges | None = None
    report: ReportArtifact | None = None
    pull_request: PullRequest | None = None
    failure_reason: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    #: Rondas de corrección automática, en orden (ADR 0015). Vacío si la ronda
    #: inicial pasó qa o si el bucle está desactivado.
    repairs: tuple[RepairRound, ...] = ()
    #: En qué ronda se logró el verde: 0 = ronda inicial, N = corrección N. `None`
    #: si el pipeline aún corre, falló o fue vetado sin llegar a un verde.
    resolved_attempt: int | None = None
    #: Coste acumulado (presupuesto asignado al developer, inicial + correcciones).
    budget_usd: float = 0.0
    #: Fase de diseño de una tarea visual (ADR 0019). `None` en una tarea no
    #: visual: no toca `PIPELINE_PHASE_ORDER`, así que un registro anterior se lee
    #: sin cambios.
    design: DesignPhase | None = None
    #: Fase de investigación previa (ADR 0020). `None` en una tarea sin
    #: "Investigar antes", con el mismo criterio de compatibilidad que `design`.
    research: ResearchPhase | None = None

    def __post_init__(self) -> None:
        if not self.execution_id.strip():
            raise DomainValidationError("El pipeline necesita el identificador de la ejecución.")
        if not self.requested_by.strip():
            raise DomainValidationError("El pipeline debe registrar quién lo lanzó.")

        # Las rondas de corrección se numeran 1, 2, 3… sin saltos: el orden de la
        # tupla es el orden en que ocurrieron.
        if tuple(r.attempt for r in self.repairs) != tuple(range(1, len(self.repairs) + 1)):
            raise DomainValidationError(
                "Las rondas de corrección deben numerarse consecutivamente desde 1."
            )

        # `resolved_attempt` apunta a la ronda inicial (0) o a una corrección real.
        if self.resolved_attempt is not None and not (
            0 <= self.resolved_attempt <= len(self.repairs)
        ):
            raise DomainValidationError(
                "La ronda que resolvió el pipeline no corresponde a ninguna ronda registrada."
            )

        if self.budget_usd < 0:
            raise DomainValidationError("El coste acumulado no puede ser negativo.")

        # Todas las fases, en su orden canónico: así una consulta siempre puede
        # decir en qué fase quedó, aunque el pipeline no llegara al final.
        if tuple(p.name for p in self.phases) != PIPELINE_PHASE_ORDER:
            raise DomainValidationError(
                "El pipeline debe registrar todas sus fases, en su orden canónico."
            )

        # Un estado terminal exige un fin registrado; uno en curso, que no lo haya.
        terminal = self.status in TERMINAL_PIPELINE_STATUSES
        if terminal and self.finished_at is None:
            raise DomainValidationError("Un pipeline terminado debe registrar cuándo acabó.")
        if not terminal and self.finished_at is not None:
            raise DomainValidationError("Un pipeline en curso no puede tener fecha de fin.")

        # Un veto solo es coherente con hallazgos que lo justifiquen (ADR 0013).
        if self.status is PipelineStatus.SECURITY_VETOED and (
            self.security is None or not self.security.vetoed or not self.security.findings
        ):
            raise DomainValidationError(
                "Un pipeline vetado por seguridad debe registrar el veto y sus hallazgos."
            )

        # La pausa de diseño y el estado de la fase de diseño no pueden discrepar
        # (ADR 0019): si el pipeline espera aprobación de diseño, hay un mockup
        # esperándola.
        if self.status is PipelineStatus.AWAITING_DESIGN_APPROVAL and (
            self.design is None or self.design.status is not DesignStatus.AWAITING_APPROVAL
        ):
            raise DomainValidationError(
                "Un pipeline en espera de diseño debe registrar un mockup pendiente de aprobar."
            )

        # Misma coherencia para la pausa de investigación (ADR 0020).
        if self.status is PipelineStatus.AWAITING_RESEARCH_APPROVAL and (
            self.research is None or self.research.status is not ResearchStatus.AWAITING_APPROVAL
        ):
            raise DomainValidationError(
                "Un pipeline en espera de investigación debe registrar un informe "
                "pendiente de aprobar."
            )

    def phase(self, name: PipelinePhaseName) -> PipelinePhaseResult:
        """La fase pedida. Siempre existe: todas se guardan."""
        return next(p for p in self.phases if p.name == name)
