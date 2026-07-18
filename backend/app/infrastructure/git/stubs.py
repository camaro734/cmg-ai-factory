"""STUB del proveedor GitHub. NO hay integración real.

Sin tokens, sin red, sin escritura en repositorios remotos.
"""

from __future__ import annotations

from app.core.exceptions import NotImplementedAdapterError
from app.domain.ports.git_provider import GitProvider, PullRequest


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
