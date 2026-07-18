"""Puerto de proveedor Git/forja (GitHub y equivalentes).

Nota de seguridad: este contrato no expone ninguna operación de despliegue ni de
merge. Los Pull Requests siempre los aprueba una persona (ver AGENTS.md).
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
