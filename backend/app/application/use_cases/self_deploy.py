"""Caso de uso SelfDeploy: el autodespliegue de la fábrica (ADR 0017).

Lleva `main` a producción, en orden: **drenar** (no desplegar con pipelines en
vuelo) → git pull → dependencias → migraciones (siempre; es idempotente) →
build del frontend (si cambió) → reinicio de servicios → healthcheck. Si el healthcheck falla,
**revierte** al commit anterior, reinicia y vuelve a comprobar: nunca deja el
servicio caído.

Corre **fuera** del proceso del backend (unidad `afa-deploy.service`, ADR 0017),
porque reinicia el backend: un servicio no puede reiniciarse a sí mismo desde
dentro. Aquí solo vive la orquestación, con puertos inyectados; los procesos
reales (`git`, `uv`, `alembic`, `npm`, `systemctl`, HTTP) viven en infraestructura
y se sustituyen por dobles en los tests.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

from app.core.logging import get_logger
from app.domain.entities.deploy import (
    DeployPhaseName,
    DeployPhaseResult,
    DeployPhaseStatus,
    DeployRun,
    DeployStatus,
)
from app.domain.entities.pipeline import PipelineStatus
from app.domain.ports.deploy_ports import (
    DeployCommand,
    DeployCommandRunner,
    HealthChecker,
    ServiceRestarter,
)
from app.domain.ports.deploy_registry import DeployRegistry
from app.domain.ports.pipeline_registry import PipelineRegistry
from app.domain.services import deploy_rules

logger = get_logger(__name__)

DRAIN_TIMEOUT = "No se desplegó: hay un pipeline en vuelo y no se drenó a tiempo."
PULL_FAILED = "Falló git pull: el checkout de producción no se pudo actualizar."
DEPENDENCIES_FAILED = "Falló la instalación de dependencias (uv sync)."
MIGRATIONS_FAILED = "Falló la migración de la base de datos (alembic upgrade)."
FRONTEND_BUILD_FAILED = "Falló la construcción del frontend."
RESTART_FAILED = "Falló el reinicio de los servicios."
HEALTHCHECK_FAILED = "El servicio no respondió sano tras desplegar."
ROLLBACK_HEALTHY = "Healthcheck en rojo: revertido al commit anterior; el servicio está sano."
ROLLBACK_FAILED = "El servicio NO respondió sano ni tras revertir. Requiere atención humana."
DEPLOY_OK = "Desplegado y sano."


class _Halt(Exception):  # noqa: N818 - control de flujo interno
    """Detiene el despliegue en una fase que falló, arrastrando el registro."""

    def __init__(self, record: DeployRun, reason: str, *, rollback: bool) -> None:
        self.record = record
        self.reason = reason
        self.rollback = rollback
        super().__init__(reason)


class SelfDeploy:
    def __init__(
        self,
        deploys: DeployRegistry,
        pipelines: PipelineRegistry,
        commands: DeployCommandRunner,
        services: ServiceRestarter,
        health: HealthChecker,
        *,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        drain_attempts: int = 30,
        drain_wait_seconds: float = 10.0,
        health_attempts: int = 10,
        health_wait_seconds: float = 3.0,
    ) -> None:
        self._deploys = deploys
        self._pipelines = pipelines
        self._commands = commands
        self._services = services
        self._health = health
        self._now = now
        self._sleep = sleep
        self._drain_attempts = drain_attempts
        self._drain_wait_seconds = drain_wait_seconds
        self._health_attempts = health_attempts
        self._health_wait_seconds = health_wait_seconds

    def run(self, deploy_id: str) -> DeployRun | None:
        """Ejecuta el despliegue pendiente. Devuelve el registro terminal (o None)."""
        record = self._deploys.get(deploy_id)
        if record is None or record.status is not DeployStatus.RUNNING:
            return record

        try:
            record = self._drain(record)
            record, from_commit, changed = self._pull(record)
            record = self._dependencies(record)
            record = self._migrations(record)
            record = self._frontend_build(record, changed)
            record = self._restart(record)
            record = self._healthcheck(record)
            record = self._end_phase(record, DeployPhaseName.ROLLBACK, DeployPhaseStatus.SKIPPED)
            return self._finalize(record, DeployStatus.SUCCEEDED, reason=DEPLOY_OK)
        except _Halt as halt:
            record = halt.record
            if not halt.rollback or from_commit_missing(record):
                # No se llegó a mover el checkout (drain o pull fallidos): nada que
                # revertir, y el servicio no se tocó.
                record = self._skip_pending(record)
                return self._finalize(record, DeployStatus.FAILED, reason=halt.reason)
            return self._rollback(record, halt.reason)

    # --- Fases --------------------------------------------------------------

    def _drain(self, record: DeployRun) -> DeployRun:
        record = self._start_phase(record, DeployPhaseName.DRAIN)
        for intento in range(self._drain_attempts):
            if not self._pipeline_in_flight():
                return self._end_phase(record, DeployPhaseName.DRAIN, DeployPhaseStatus.SUCCEEDED)
            record = self._append_log(record, f"Pipeline en vuelo; espero ({intento + 1}).")
            self._sleep(self._drain_wait_seconds)
        record = self._end_phase(
            record, DeployPhaseName.DRAIN, DeployPhaseStatus.FAILED, detail=DRAIN_TIMEOUT
        )
        raise _Halt(record, DRAIN_TIMEOUT, rollback=False)

    def _pipeline_in_flight(self) -> bool:
        return any(p.status is PipelineStatus.RUNNING for p in self._pipelines.list_all())

    def _pull(self, record: DeployRun) -> tuple[DeployRun, str | None, str]:
        record = self._start_phase(record, DeployPhaseName.PULL)

        antes = self._commands.run(DeployCommand.CURRENT_COMMIT)
        from_commit = antes.output.strip() or None
        record = replace(record, from_commit=from_commit)

        fetch = self._commands.run(DeployCommand.FETCH)
        if not fetch.ok:
            record = self._fail_phase(record, DeployPhaseName.PULL, PULL_FAILED, fetch.output)
            raise _Halt(record, PULL_FAILED, rollback=False)

        changed = self._commands.run(DeployCommand.CHANGED_FILES)

        pull = self._commands.run(DeployCommand.PULL)
        if not pull.ok:
            record = self._fail_phase(record, DeployPhaseName.PULL, PULL_FAILED, pull.output)
            raise _Halt(record, PULL_FAILED, rollback=False)

        despues = self._commands.run(DeployCommand.CURRENT_COMMIT)
        record = replace(record, to_commit=despues.output.strip() or None)
        record = self._append_log(record, f"Actualizado a {record.to_commit or '?'}.")
        record = self._end_phase(record, DeployPhaseName.PULL, DeployPhaseStatus.SUCCEEDED)
        return record, from_commit, changed.output

    def _dependencies(self, record: DeployRun) -> DeployRun:
        record = self._start_phase(record, DeployPhaseName.DEPENDENCIES)
        result = self._commands.run(DeployCommand.UV_SYNC)
        if not result.ok:
            record = self._fail_phase(
                record, DeployPhaseName.DEPENDENCIES, DEPENDENCIES_FAILED, result.output
            )
            raise _Halt(record, DEPENDENCIES_FAILED, rollback=True)
        return self._end_phase(record, DeployPhaseName.DEPENDENCIES, DeployPhaseStatus.SUCCEEDED)

    def _migrations(self, record: DeployRun) -> DeployRun:
        # `alembic upgrade head` corre SIEMPRE, no solo cuando el diff toca
        # `alembic/versions`: es idempotente y barato al día, y el diff no ve
        # una migración que ya estaba en el checkout sin aplicar (incidencia
        # del 2026-08-06, en la que ese hueco tumbó el arranque del backend).
        record = self._start_phase(record, DeployPhaseName.MIGRATIONS)
        result = self._commands.run(DeployCommand.ALEMBIC_UPGRADE)
        if not result.ok:
            record = self._fail_phase(
                record, DeployPhaseName.MIGRATIONS, MIGRATIONS_FAILED, result.output
            )
            raise _Halt(record, MIGRATIONS_FAILED, rollback=True)
        return self._end_phase(record, DeployPhaseName.MIGRATIONS, DeployPhaseStatus.SUCCEEDED)

    def _frontend_build(self, record: DeployRun, changed: str) -> DeployRun:
        record = self._start_phase(record, DeployPhaseName.FRONTEND_BUILD)
        if not deploy_rules.frontend_changed(changed):
            return self._end_phase(
                record,
                DeployPhaseName.FRONTEND_BUILD,
                DeployPhaseStatus.SKIPPED,
                detail="El frontend no cambió.",
            )
        result = self._commands.run(DeployCommand.NPM_BUILD)
        if not result.ok:
            record = self._fail_phase(
                record, DeployPhaseName.FRONTEND_BUILD, FRONTEND_BUILD_FAILED, result.output
            )
            raise _Halt(record, FRONTEND_BUILD_FAILED, rollback=True)
        return self._end_phase(record, DeployPhaseName.FRONTEND_BUILD, DeployPhaseStatus.SUCCEEDED)

    def _restart(self, record: DeployRun) -> DeployRun:
        record = self._start_phase(record, DeployPhaseName.RESTART)
        result = self._services.restart()
        if not result.ok:
            record = self._fail_phase(
                record, DeployPhaseName.RESTART, RESTART_FAILED, result.output
            )
            raise _Halt(record, RESTART_FAILED, rollback=True)
        return self._end_phase(record, DeployPhaseName.RESTART, DeployPhaseStatus.SUCCEEDED)

    def _healthcheck(self, record: DeployRun) -> DeployRun:
        record = self._start_phase(record, DeployPhaseName.HEALTHCHECK)
        if self._healthy():
            return self._end_phase(record, DeployPhaseName.HEALTHCHECK, DeployPhaseStatus.SUCCEEDED)
        record = self._fail_phase(record, DeployPhaseName.HEALTHCHECK, HEALTHCHECK_FAILED, "")
        raise _Halt(record, HEALTHCHECK_FAILED, rollback=True)

    def _healthy(self) -> bool:
        for _ in range(self._health_attempts):
            if self._health.check().ok:
                return True
            self._sleep(self._health_wait_seconds)
        return False

    # --- Reversión ----------------------------------------------------------

    def _rollback(self, record: DeployRun, reason: str) -> DeployRun:
        record = self._start_phase(record, DeployPhaseName.ROLLBACK)
        record = self._append_log(
            record, f"Revirtiendo a {record.from_commit or '?'} por: {reason}"
        )

        checkout = self._commands.run(DeployCommand.CHECKOUT, arg=record.from_commit or "")
        restart = self._services.restart()
        healthy = checkout.ok and restart.ok and self._healthy()

        if healthy:
            record = self._end_phase(
                record,
                DeployPhaseName.ROLLBACK,
                DeployPhaseStatus.SUCCEEDED,
                detail=ROLLBACK_HEALTHY,
            )
            record = replace(record, rolled_back=True)
            return self._finalize(record, DeployStatus.ROLLED_BACK, reason=ROLLBACK_HEALTHY)

        record = self._end_phase(
            record, DeployPhaseName.ROLLBACK, DeployPhaseStatus.FAILED, detail=ROLLBACK_FAILED
        )
        record = replace(record, rolled_back=True)
        return self._finalize(record, DeployStatus.FAILED, reason=ROLLBACK_FAILED)

    # --- Manejo del registro ------------------------------------------------

    def _start_phase(self, record: DeployRun, name: DeployPhaseName) -> DeployRun:
        ahora = self._now()
        phases = deploy_rules.with_phase(
            record.phases, name, DeployPhaseStatus.RUNNING, started_at=ahora
        )
        actualizado = replace(record, phases=phases, updated_at=ahora)
        self._deploys.update(actualizado)
        return actualizado

    def _end_phase(
        self,
        record: DeployRun,
        name: DeployPhaseName,
        status: DeployPhaseStatus,
        *,
        detail: str | None = None,
    ) -> DeployRun:
        ahora = self._now()
        phases = deploy_rules.with_phase(
            record.phases, name, status, detail=detail, finished_at=ahora
        )
        actualizado = replace(record, phases=phases, updated_at=ahora)
        self._deploys.update(actualizado)
        return actualizado

    def _fail_phase(
        self, record: DeployRun, name: DeployPhaseName, reason: str, output: str
    ) -> DeployRun:
        record = self._append_log(record, output) if output.strip() else record
        return self._end_phase(record, name, DeployPhaseStatus.FAILED, detail=reason)

    def _skip_pending(self, record: DeployRun) -> DeployRun:
        """Marca `skipped` toda fase que quedara pendiente (drain/pull fallidos)."""
        phases = tuple(
            DeployPhaseResult(
                name=p.name,
                status=DeployPhaseStatus.SKIPPED,
                detail=p.detail,
                started_at=p.started_at,
                finished_at=p.finished_at,
            )
            if p.status is DeployPhaseStatus.PENDING
            else p
            for p in record.phases
        )
        actualizado = replace(record, phases=phases, updated_at=self._now())
        self._deploys.update(actualizado)
        return actualizado

    def _append_log(self, record: DeployRun, line: str) -> DeployRun:
        recorte = line.strip()[:1000]
        if not recorte:
            return record
        return replace(record, log=record.log + (recorte,), updated_at=self._now())

    def _finalize(self, record: DeployRun, status: DeployStatus, *, reason: str) -> DeployRun:
        ahora = self._now()
        terminado = replace(
            record,
            status=status,
            failure_reason=None if status is DeployStatus.SUCCEEDED else reason,
            finished_at=ahora,
            updated_at=ahora,
        )
        self._deploys.update(terminado)
        logger.info("despliegue_terminado", deploy_id=record.deploy_id, status=status.value)
        return terminado


def from_commit_missing(record: DeployRun) -> bool:
    """True si no se conoce el commit anterior: no se puede revertir a ciegas."""
    return not (record.from_commit or "").strip()
