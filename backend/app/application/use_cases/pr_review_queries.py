"""Consulta de la revisión automática de un Pull Request (IA).

De solo lectura: la revisión ya se generó, dentro de la Entrega, justo
después de abrir el Pull Request. Este caso de uso solo expone lo que ya se
guardó (`domain/ports/pr_review_registry.py`).
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.domain.entities.execution import ExecutionId
from app.domain.entities.pr_review import PullRequestReview
from app.domain.exceptions import DomainValidationError
from app.domain.ports.pr_review_registry import PullRequestReviewRegistry

REVIEW_NOT_FOUND = "No existe una revisión automática para esa ejecución."


class GetPullRequestReview:
    def __init__(self, registry: PullRequestReviewRegistry) -> None:
        self._registry = registry

    def execute(self, execution_id: str) -> PullRequestReview:
        try:
            identificador = ExecutionId(execution_id)
        except DomainValidationError as exc:
            # Un identificador mal formado y uno inexistente son el mismo caso.
            raise NotFoundError(REVIEW_NOT_FOUND) from exc

        review = self._registry.get(identificador)
        if review is None:
            raise NotFoundError(REVIEW_NOT_FOUND)
        return review
