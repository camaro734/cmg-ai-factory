"""STUBS de publicación y forja. NO hay integración real.

Sin tokens, sin red, sin escritura en repositorios remotos. Igual que el
adaptador de Claude queda desactivado hasta declarar su binario (ADR 0010), la
entrega queda desactivada hasta que un administrador prepare las credenciales de
GitHub **en el servidor** y active `AFA_DELIVERY_ENABLED` (ADR 0011). Mientras
tanto, el endpoint responde 409 y estos adaptadores no se llegan a invocar.
"""

from __future__ import annotations

from pathlib import Path

from app.core.exceptions import NotImplementedAdapterError
from app.domain.ports.git_provider import GitProvider, PullRequest
from app.domain.ports.git_publisher import GitPublisher


class GitHubProviderStub(GitProvider):
    """TODO: implementar contra la API de GitHub."""

    name = "github"

    async def create_branch(self, repository: str, branch: str, base: str) -> None:
        raise NotImplementedAdapterError("El adaptador de GitHub es un stub.")

    async def open_pull_request(
        self,
        repository: str,
        *,
        branch: str,
        base: str,
        title: str,
        body: str,
    ) -> PullRequest:
        raise NotImplementedAdapterError("El adaptador de GitHub es un stub.")


class GitPublisherStub(GitPublisher):
    """TODO: implementar `git add`/`commit`/`push` reales contra el remoto."""

    name = "git-publisher"

    def commit_all(self, *, workspace_path: Path, branch: str, message: str) -> str:
        raise NotImplementedAdapterError("El adaptador de publicación git es un stub.")

    def push_branch(self, *, repository: Path, branch: str) -> None:
        raise NotImplementedAdapterError("El adaptador de publicación git es un stub.")
