"""STUBS de publicación y forja. NO hay integración real.

Sin tokens, sin red, sin escritura en repositorios remotos. Se usan mientras
`AFA_DELIVERY_ENABLED` esté desactivado (el valor por defecto): entonces el
endpoint responde 409 y estos adaptadores no se llegan a invocar. Con la
entrega activada, `app/main.py` monta en su lugar los adaptadores reales
(`app/infrastructure/git/git_publisher.py` y
`app/infrastructure/git/github_cli_provider.py`), y solo entonces hace falta
que un administrador haya preparado las credenciales de GitHub **en el
servidor** (ADR 0011).
"""

from __future__ import annotations

from pathlib import Path

from app.core.exceptions import NotImplementedAdapterError
from app.domain.ports.git_provider import GitProvider, PullRequest, RemoteRepository
from app.domain.ports.git_publisher import GitPublisher


class GitHubProviderStub(GitProvider):
    """TODO: implementar contra la API de GitHub."""

    name = "github"

    async def create_repository(
        self, owner: str, name: str, *, private: bool, description: str
    ) -> RemoteRepository:
        raise NotImplementedAdapterError("El adaptador de GitHub es un stub.")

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

    async def merge_pull_request(self, repository: str, *, number: int, method: str) -> None:
        raise NotImplementedAdapterError("El adaptador de GitHub es un stub.")

    async def close_pull_request(self, repository: str, *, number: int, comment: str) -> None:
        raise NotImplementedAdapterError("El adaptador de GitHub es un stub.")


class GitPublisherStub(GitPublisher):
    """TODO: implementar `git add`/`commit`/`push` reales contra el remoto."""

    name = "git-publisher"

    def commit_all(self, *, workspace_path: Path, branch: str, message: str) -> str:
        raise NotImplementedAdapterError("El adaptador de publicación git es un stub.")

    def push_branch(self, *, repository: Path, branch: str) -> None:
        raise NotImplementedAdapterError("El adaptador de publicación git es un stub.")
