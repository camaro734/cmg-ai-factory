"""Puerto de proveedor Git/forja (GitHub y equivalentes).

Nota de seguridad (ADR 0011, revisitada por el ADR 0017): abrir Pull Requests
nunca fusiona nada por sí solo. La fusión (`merge_pull_request`) y el cierre con
motivo (`close_pull_request`) SÍ existen ahora, pero **solo** las dispara la
aprobación (o el rechazo) explícita de un administrador desde la UI: la fábrica
ejecuta el clic de la persona, no decide por ella. Es la **única** intervención
humana entre aprobar el plan y tener el cambio en producción (ADR 0017).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PullRequest:
    number: int
    url: str
    title: str
    branch: str


class GitProvider(ABC):
    name: str

    @abstractmethod
    async def create_branch(self, repository: str, branch: str, base: str) -> None: ...

    @abstractmethod
    async def open_pull_request(
        self,
        repository: str,
        *,
        branch: str,
        base: str,
        title: str,
        body: str,
    ) -> PullRequest: ...

    @abstractmethod
    async def merge_pull_request(self, repository: str, *, number: int, method: str) -> None:
        """Fusiona el Pull Request `number` con el método pedido (merge/squash/rebase).

        La dispara EXCLUSIVAMENTE la aprobación de un administrador (ADR 0017). Un
        fallo (conflicto, checks en rojo, permiso) se traduce en `GitPublishError`.
        """

    @abstractmethod
    async def close_pull_request(self, repository: str, *, number: int, comment: str) -> None:
        """Cierra el Pull Request `number` dejando `comment` como motivo del rechazo."""
