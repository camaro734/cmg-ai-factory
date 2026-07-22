"""Consulta de despliegues (ADR 0017). Solo lectura."""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.deploy import DeployRun
from app.domain.ports.deploy_registry import DeployRegistry

DEPLOY_NOT_FOUND = "No existe el despliegue solicitado."


class GetDeploy:
    def __init__(self, deploys: DeployRegistry) -> None:
        self._deploys = deploys

    def execute(self, deploy_id: str) -> DeployRun:
        record = self._deploys.get(deploy_id)
        if record is None:
            raise NotFoundError(DEPLOY_NOT_FOUND)
        return record

    def latest(self) -> DeployRun | None:
        """El despliegue más reciente, o None si nunca hubo uno."""
        registros = self._deploys.list_all()
        return registros[-1] if registros else None
