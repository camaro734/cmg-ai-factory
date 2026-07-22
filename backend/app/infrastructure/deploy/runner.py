"""Punto de entrada del proceso de despliegue (ADR 0017).

Lo arranca la unidad `afa-deploy.service`, **fuera** del backend, porque el
despliegue reinicia el backend y un servicio no puede reiniciarse a sí mismo desde
dentro. Toma el despliegue pendiente (el que el backend dejó `running`), lo ejecuta
con `SelfDeploy` y, si venía de una aprobación, cierra la ejecución que lo disparó
en `deployed` o `deploy_failed`.

    python -m app.infrastructure.deploy.runner

No recibe argumentos: busca el despliegue en curso en el registro. Así el backend
solo tiene que crear el registro y arrancar la unidad, sin pasar estado por argv.
"""

from __future__ import annotations

import os
import time
from dataclasses import replace
from datetime import UTC, datetime

from app.application.use_cases.self_deploy import SelfDeploy
from app.core.config import ApiKeyEntry, load_settings
from app.core.logging import configure_logging, get_logger
from app.domain.entities.deploy import DeployRun, DeployStatus
from app.domain.entities.execution import ExecutionId, ExecutionStatus
from app.domain.ports.execution_registry import ExecutionRegistry
from app.domain.services import execution_rules
from app.infrastructure.deploy.adapters import (
    HttpHealthChecker,
    SubprocessDeployCommandRunner,
    SystemctlServiceRestarter,
)
from app.infrastructure.state.backends import build_state_backends

logger = get_logger(__name__)


def main() -> int:
    configure_logging()
    settings = load_settings()
    backends = build_state_backends(settings)

    pendiente = _pending_deploy(backends.deploy_registry.list_all())
    if pendiente is None:
        logger.info("despliegue_sin_pendiente")
        return 0

    api_key = _first_api_key(settings.api_keys)
    self_deploy = SelfDeploy(
        backends.deploy_registry,
        backends.pipeline_registry,
        SubprocessDeployCommandRunner(
            repo_path=settings.deploy_repo_path,
            backend_path=settings.deploy_repo_path / "backend",
            frontend_path=settings.deploy_repo_path / "frontend",
            git_binary=settings.deploy_git_binary,
            uv_binary=settings.deploy_uv_binary,
            npm_binary=settings.deploy_npm_binary,
            default_branch=settings.deploy_default_branch,
            env=dict(os.environ),
        ),
        SystemctlServiceRestarter(
            sudo_binary=settings.deploy_sudo_binary,
            systemctl_binary=settings.deploy_systemctl_binary,
            units=tuple(settings.deploy_service_units),
        ),
        HttpHealthChecker(urls=tuple(settings.deploy_health_urls), api_key=api_key),
        now=lambda: datetime.now(UTC),
        sleep=time.sleep,
    )

    resultado = self_deploy.run(pendiente.deploy_id)
    if resultado is not None:
        _close_execution(backends.execution_registry, resultado)
    return 0


def _pending_deploy(deploys: tuple[DeployRun, ...]) -> DeployRun | None:
    """El despliegue en curso más reciente. `list_all` viene ordenado por inicio."""
    corriendo = [d for d in deploys if d.status is DeployStatus.RUNNING]
    return corriendo[-1] if corriendo else None


def _close_execution(executions: ExecutionRegistry, deploy: DeployRun) -> None:
    """Cierra la ejecución que disparó el despliegue en su estado final."""
    if deploy.execution_id is None:
        return
    try:
        identificador = ExecutionId(deploy.execution_id)
    except Exception:  # noqa: BLE001 - id inválido: nada que cerrar
        return
    ejecucion = executions.get(identificador)
    if ejecucion is None or ejecucion.status is not ExecutionStatus.DEPLOYING:
        return
    destino = (
        ExecutionStatus.DEPLOYED
        if deploy.status is DeployStatus.SUCCEEDED
        else ExecutionStatus.DEPLOY_FAILED
    )
    if not execution_rules.can_transition(ejecucion.status, destino):
        return
    executions.update(
        replace(
            ejecucion,
            status=destino,
            failure_reason=deploy.failure_reason
            if destino is ExecutionStatus.DEPLOY_FAILED
            else None,
            updated_at=datetime.now(UTC),
        )
    )
    logger.info(
        "ejecucion_cerrada_por_despliegue", execution_id=deploy.execution_id, status=destino.value
    )


def _first_api_key(api_keys: list[ApiKeyEntry]) -> str | None:
    """La primera API key declarada, para el healthcheck de `/api/v1/status`."""
    return api_keys[0].key.get_secret_value() if api_keys else None


if __name__ == "__main__":
    raise SystemExit(main())
