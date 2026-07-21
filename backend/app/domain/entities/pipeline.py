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
    - `awaiting_approval`: terminó bien; el Pull Request espera a una persona.
    - `security_vetoed`: seguridad vetó; se detuvo con hallazgos persistidos.
    - `failed`: una fase falló, venció el plazo del developer, o se interrumpió.
    """

    RUNNING = "running"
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

    def __post_init__(self) -> None:
        if not self.execution_id.strip():
            raise DomainValidationError("El pipeline necesita el identificador de la ejecución.")
        if not self.requested_by.strip():
            raise DomainValidationError("El pipeline debe registrar quién lo lanzó.")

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

    def phase(self, name: PipelinePhaseName) -> PipelinePhaseResult:
        """La fase pedida. Siempre existe: todas se guardan."""
        return next(p for p in self.phases if p.name == name)
