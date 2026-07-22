"""Entidades del autodespliegue de la fábrica (ADR 0017).

Un *despliegue* lleva `main` del checkout de producción a estar sirviendo: drenar
(no desplegar con pipelines en vuelo) → git pull → dependencias → migraciones →
build del frontend → reinicio de servicios → healthcheck. Si el healthcheck falla,
**revierte** al commit anterior y vuelve a dejar el servicio sano: nunca lo deja
caído.

Como el registro del pipeline (ADR 0014), guarda sus fases con estado y marcas de
tiempo, y una salida **ya redactada y acotada** —nunca un secreto ni la URL de la
base de datos con su contraseña—.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.domain.exceptions import DomainValidationError


class DeployPhaseName(StrEnum):
    """Fases del autodespliegue, en orden. Conjunto cerrado."""

    DRAIN = "drain"
    PULL = "pull"
    DEPENDENCIES = "dependencies"
    MIGRATIONS = "migrations"
    FRONTEND_BUILD = "frontend_build"
    RESTART = "restart"
    HEALTHCHECK = "healthcheck"
    ROLLBACK = "rollback"


DEPLOY_PHASE_ORDER: tuple[DeployPhaseName, ...] = (
    DeployPhaseName.DRAIN,
    DeployPhaseName.PULL,
    DeployPhaseName.DEPENDENCIES,
    DeployPhaseName.MIGRATIONS,
    DeployPhaseName.FRONTEND_BUILD,
    DeployPhaseName.RESTART,
    DeployPhaseName.HEALTHCHECK,
    DeployPhaseName.ROLLBACK,
)


class DeployPhaseStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class DeployStatus(StrEnum):
    """Estado global del despliegue.

    - `running`: alguna fase está en curso.
    - `succeeded`: desplegado y sano (healthcheck verde).
    - `rolled_back`: el healthcheck falló, se revirtió al commit anterior y el
      servicio volvió a quedar sano.
    - `failed`: algo falló y NI SIQUIERA la reversión dejó el servicio sano; exige
      intervención humana urgente.
    """

    RUNNING = "running"
    SUCCEEDED = "succeeded"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


TERMINAL_DEPLOY_STATUSES: frozenset[DeployStatus] = frozenset(
    {DeployStatus.SUCCEEDED, DeployStatus.ROLLED_BACK, DeployStatus.FAILED}
)


class DeployTriggerKind(StrEnum):
    """Qué disparó el despliegue: la aprobación de un cambio, o un admin a mano."""

    APPROVAL = "approval"
    MANUAL = "manual"


@dataclass(frozen=True, slots=True)
class DeployPhaseResult:
    name: DeployPhaseName
    status: DeployPhaseStatus
    detail: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.detail is not None and not self.detail.strip():
            raise DomainValidationError("El detalle de una fase, si existe, no puede estar vacío.")


@dataclass(frozen=True, slots=True)
class DeployRun:
    """Lo que la fábrica guarda de un autodespliegue. Ver ADR 0017.

    `log` son líneas **ya redactadas y acotadas**, seguras de mostrar: nunca la
    salida cruda de un proceso ni un secreto. `from_commit`/`to_commit` son SHA
    cortos, no revelan nada de la máquina.
    """

    deploy_id: str
    status: DeployStatus
    trigger: DeployTriggerKind
    triggered_by: str
    phases: tuple[DeployPhaseResult, ...]
    started_at: datetime
    updated_at: datetime
    execution_id: str | None = None
    from_commit: str | None = None
    to_commit: str | None = None
    finished_at: datetime | None = None
    failure_reason: str | None = None
    rolled_back: bool = False
    log: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.deploy_id.strip():
            raise DomainValidationError("El despliegue necesita un identificador.")
        if not self.triggered_by.strip():
            raise DomainValidationError("El despliegue debe registrar quién lo lanzó.")
        if tuple(p.name for p in self.phases) != DEPLOY_PHASE_ORDER:
            raise DomainValidationError(
                "El despliegue debe registrar todas sus fases, en su orden canónico."
            )
        terminal = self.status in TERMINAL_DEPLOY_STATUSES
        if terminal and self.finished_at is None:
            raise DomainValidationError("Un despliegue terminado debe registrar cuándo acabó.")
        if not terminal and self.finished_at is not None:
            raise DomainValidationError("Un despliegue en curso no puede tener fecha de fin.")

    def phase(self, name: DeployPhaseName) -> DeployPhaseResult:
        return next(p for p in self.phases if p.name == name)
