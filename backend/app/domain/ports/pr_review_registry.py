"""Puerto del registro de revisiones automáticas de Pull Requests (IA).

Sin base de datos (ADR 0003): un fichero JSON por ejecución. Igual que en los
demás registros, `save_new` y `update` están separados para que la exclusividad
de la creación la arbitre el sistema de ficheros y no una comprobación previa
que otra petición pudiera adelantar.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.execution import ExecutionId
from app.domain.entities.pr_review import PullRequestReview


class PullRequestReviewAlreadyExistsError(Exception):
    """Ya existe una revisión para ese execution_id. Lo lanza `save_new`."""


class PullRequestReviewRegistry(ABC):
    @abstractmethod
    def save_new(self, review: PullRequestReview) -> None:
        """Crea el registro. Lanza PullRequestReviewAlreadyExistsError si ya existía."""

    @abstractmethod
    def update(self, review: PullRequestReview) -> None:
        """Reemplaza un registro existente, de forma atómica."""

    @abstractmethod
    def get(self, execution_id: ExecutionId) -> PullRequestReview | None: ...

    @abstractmethod
    def list_all(self) -> tuple[PullRequestReview, ...]:
        """Registros legibles. Los ilegibles se omiten, no rompen el listado."""
