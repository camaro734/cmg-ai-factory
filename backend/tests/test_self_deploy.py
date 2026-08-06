"""Autodespliegue de la fábrica (ADR 0017), de extremo a extremo con dobles.

Ningún test lanza git, uv, alembic, npm, systemctl ni HTTP: el runner de
comandos, el reinicio de servicios y el healthcheck se sustituyen por dobles. El
registro de despliegues y el de pipelines son reales (JSON en `tmp_path`). El
reloj es fijo y `sleep` es un no-op: los reintentos no duermen.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.use_cases.self_deploy import SelfDeploy
from app.domain.entities.deploy import (
    DeployPhaseName,
    DeployPhaseStatus,
    DeployRun,
    DeployStatus,
    DeployTriggerKind,
)
from app.domain.entities.pipeline import PipelineRun, PipelineStatus
from app.domain.entities.project_key import ProjectKey
from app.domain.ports.deploy_ports import (
    DeployCommand,
    DeployCommandResult,
    DeployCommandRunner,
    HealthChecker,
    HealthResult,
    ServiceRestarter,
)
from app.domain.services import deploy_rules, pipeline_rules
from app.infrastructure.state.json_deploy_registry import JsonDeployRegistry
from app.infrastructure.state.json_pipeline_registry import JsonPipelineRegistry

FIXED = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)


class RunnerFalso(DeployCommandRunner):
    """Devuelve éxito salvo para los comandos declarados en `fallan`."""

    def __init__(self, *, changed: str = "", fallan: set[DeployCommand] | None = None) -> None:
        self.llamadas: list[tuple[DeployCommand, str | None]] = []
        self._changed = changed
        self._fallan = fallan or set()

    def run(self, command: DeployCommand, *, arg: str | None = None) -> DeployCommandResult:
        self.llamadas.append((command, arg))
        if command in self._fallan:
            return DeployCommandResult(ok=False, output="boom")
        if command is DeployCommand.CURRENT_COMMIT:
            return DeployCommandResult(ok=True, output="sha-old")
        if command is DeployCommand.CHANGED_FILES:
            return DeployCommandResult(ok=True, output=self._changed)
        return DeployCommandResult(ok=True, output="")


class ReinicioFalso(ServiceRestarter):
    def __init__(self, ok: bool = True) -> None:
        self.veces = 0
        self._ok = ok

    def restart(self) -> DeployCommandResult:
        self.veces += 1
        return DeployCommandResult(ok=self._ok)


class SaludFalsa(HealthChecker):
    """Devuelve los resultados de `secuencia` en orden; el último se repite."""

    def __init__(self, secuencia: list[bool]) -> None:
        self.veces = 0
        self._secuencia = secuencia

    def check(self) -> HealthResult:
        indice = min(self.veces, len(self._secuencia) - 1)
        self.veces += 1
        return HealthResult(ok=self._secuencia[indice])


@pytest.fixture
def deploys(tmp_path: Path) -> JsonDeployRegistry:
    return JsonDeployRegistry(tmp_path / "deploys")


@pytest.fixture
def pipelines(tmp_path: Path) -> JsonPipelineRegistry:
    return JsonPipelineRegistry(tmp_path / "pipelines")


def _nuevo_despliegue(deploys: JsonDeployRegistry) -> str:
    record = DeployRun(
        deploy_id="deploy--test1",
        status=DeployStatus.RUNNING,
        trigger=DeployTriggerKind.MANUAL,
        triggered_by="admin",
        phases=deploy_rules.initial_phases(),
        started_at=FIXED,
        updated_at=FIXED,
    )
    deploys.save_new(record)
    return record.deploy_id


def _pipeline_en_vuelo(pipelines: JsonPipelineRegistry) -> None:
    pipelines.save_new(
        PipelineRun(
            execution_id="exec--vuelo--0123456789ab",
            project_key=ProjectKey.FACTORY,
            branch="ai/task/x",
            status=PipelineStatus.RUNNING,
            phases=pipeline_rules.initial_phases(),
            started_at=FIXED,
            updated_at=FIXED,
            requested_by="admin",
        )
    )


def _construir(
    deploys: JsonDeployRegistry,
    pipelines: JsonPipelineRegistry,
    *,
    runner: RunnerFalso,
    reinicio: ReinicioFalso,
    salud: SaludFalsa,
    drain_attempts: int = 3,
) -> SelfDeploy:
    return SelfDeploy(
        deploys,
        pipelines,
        runner,
        reinicio,
        salud,
        now=lambda: FIXED,
        sleep=lambda _s: None,
        drain_attempts=drain_attempts,
        drain_wait_seconds=0.0,
        health_attempts=2,
        health_wait_seconds=0.0,
    )


# --- Camino feliz -----------------------------------------------------------


def test_despliegue_feliz_sin_frontend(
    deploys: JsonDeployRegistry, pipelines: JsonPipelineRegistry
) -> None:
    runner = RunnerFalso(changed="backend/app/core/config.py")
    reinicio = ReinicioFalso()
    salud = SaludFalsa([True])
    deploy_id = _nuevo_despliegue(deploys)

    _construir(deploys, pipelines, runner=runner, reinicio=reinicio, salud=salud).run(deploy_id)

    record = deploys.get(deploy_id)
    assert record is not None
    assert record.status is DeployStatus.SUCCEEDED
    assert record.from_commit == "sha-old"
    # Las migraciones corren SIEMPRE, toque o no el diff `alembic/versions`:
    # el diff no ve una migración que ya estaba en el checkout sin aplicar
    # (incidencia del 2026-08-06). `upgrade head` al día es un no-op barato.
    assert record.phase(DeployPhaseName.MIGRATIONS).status is DeployPhaseStatus.SUCCEEDED
    assert DeployCommand.ALEMBIC_UPGRADE in [c for c, _ in runner.llamadas]
    assert record.phase(DeployPhaseName.FRONTEND_BUILD).status is DeployPhaseStatus.SKIPPED
    assert record.phase(DeployPhaseName.HEALTHCHECK).status is DeployPhaseStatus.SUCCEEDED
    assert record.phase(DeployPhaseName.ROLLBACK).status is DeployPhaseStatus.SKIPPED
    assert reinicio.veces == 1


def test_migraciones_y_frontend_corren_cuando_el_diff_los_toca(
    deploys: JsonDeployRegistry, pipelines: JsonPipelineRegistry
) -> None:
    runner = RunnerFalso(changed="backend/alembic/versions/x_new.py\nfrontend/src/app/page.tsx")
    deploy_id = _nuevo_despliegue(deploys)

    _construir(
        deploys, pipelines, runner=runner, reinicio=ReinicioFalso(), salud=SaludFalsa([True])
    ).run(deploy_id)

    record = deploys.get(deploy_id)
    assert record is not None
    assert record.phase(DeployPhaseName.MIGRATIONS).status is DeployPhaseStatus.SUCCEEDED
    assert record.phase(DeployPhaseName.FRONTEND_BUILD).status is DeployPhaseStatus.SUCCEEDED
    comandos = [c for c, _ in runner.llamadas]
    assert DeployCommand.ALEMBIC_UPGRADE in comandos
    assert DeployCommand.NPM_BUILD in comandos


# --- Rollback ---------------------------------------------------------------


def test_healthcheck_en_rojo_revierte_y_deja_el_servicio_sano(
    deploys: JsonDeployRegistry, pipelines: JsonPipelineRegistry
) -> None:
    runner = RunnerFalso()
    reinicio = ReinicioFalso()
    # Primer healthcheck (tras desplegar): rojo, rojo. Tras revertir: verde.
    salud = SaludFalsa([False, False, True])
    deploy_id = _nuevo_despliegue(deploys)

    _construir(deploys, pipelines, runner=runner, reinicio=reinicio, salud=salud).run(deploy_id)

    record = deploys.get(deploy_id)
    assert record is not None
    assert record.status is DeployStatus.ROLLED_BACK
    assert record.rolled_back is True
    assert record.phase(DeployPhaseName.ROLLBACK).status is DeployPhaseStatus.SUCCEEDED
    # Se hizo checkout al commit anterior y se reinició dos veces (desplegar + revertir).
    assert (DeployCommand.CHECKOUT, "sha-old") in runner.llamadas
    assert reinicio.veces == 2


def test_si_ni_la_reversion_sana_queda_deploy_failed(
    deploys: JsonDeployRegistry, pipelines: JsonPipelineRegistry
) -> None:
    salud = SaludFalsa([False])  # nunca verde
    deploy_id = _nuevo_despliegue(deploys)

    _construir(deploys, pipelines, runner=RunnerFalso(), reinicio=ReinicioFalso(), salud=salud).run(
        deploy_id
    )

    record = deploys.get(deploy_id)
    assert record is not None
    assert record.status is DeployStatus.FAILED
    assert record.rolled_back is True


# --- Drenaje ----------------------------------------------------------------


def test_no_despliega_con_un_pipeline_en_vuelo_y_agota_el_drenaje(
    deploys: JsonDeployRegistry, pipelines: JsonPipelineRegistry
) -> None:
    _pipeline_en_vuelo(pipelines)
    runner = RunnerFalso()
    reinicio = ReinicioFalso()
    deploy_id = _nuevo_despliegue(deploys)

    _construir(
        deploys,
        pipelines,
        runner=runner,
        reinicio=reinicio,
        salud=SaludFalsa([True]),
        drain_attempts=2,
    ).run(deploy_id)

    record = deploys.get(deploy_id)
    assert record is not None
    assert record.status is DeployStatus.FAILED
    assert record.phase(DeployPhaseName.DRAIN).status is DeployPhaseStatus.FAILED
    # Nada se tocó: ni git, ni reinicio.
    assert runner.llamadas == []
    assert reinicio.veces == 0
    # Las fases posteriores quedan omitidas, no pendientes.
    assert record.phase(DeployPhaseName.PULL).status is DeployPhaseStatus.SKIPPED


def test_un_pull_fallido_no_reinicia_ni_revierte(
    deploys: JsonDeployRegistry, pipelines: JsonPipelineRegistry
) -> None:
    runner = RunnerFalso(fallan={DeployCommand.PULL})
    reinicio = ReinicioFalso()
    deploy_id = _nuevo_despliegue(deploys)

    _construir(deploys, pipelines, runner=runner, reinicio=reinicio, salud=SaludFalsa([True])).run(
        deploy_id
    )

    record = deploys.get(deploy_id)
    assert record is not None
    assert record.status is DeployStatus.FAILED
    assert record.phase(DeployPhaseName.PULL).status is DeployPhaseStatus.FAILED
    assert reinicio.veces == 0
    assert (DeployCommand.CHECKOUT, "sha-old") not in runner.llamadas
