"""Revisión automática de Pull Requests (IA).

Solo lectura: la revisión se genera sola, dentro de la Entrega, justo después
de abrir el Pull Request con éxito (ver
`application/use_cases/delivery_commands.py`). Este endpoint solo expone lo
que ya se guardó (`domain/ports/pr_review_registry.py`). No publica nada en
GitHub, no aprueba, no fusiona y no modifica código: es una recomendación para
quien revise el Pull Request.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_pull_request_review
from app.api.security import require_permission
from app.api.v1.schemas import PullRequestReviewResponse
from app.application.use_cases.pr_review_queries import GetPullRequestReview
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(tags=["pr-review"])


@router.get(
    "/executions/{execution_id}/pr-review",
    response_model=PullRequestReviewResponse,
)
async def get_execution_pr_review(
    execution_id: str,
    use_case: Annotated[GetPullRequestReview, Depends(get_pull_request_review)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.READ_PR_REVIEWS))
    ],
) -> PullRequestReviewResponse:
    """Devuelve la revisión automática guardada para esta ejecución.

    404 si la ejecución no existe, o si su Pull Request no llegó a revisarse
    —por ejemplo, porque la revisión automática no estaba activada en esta
    instancia, o el proveedor de LLM falló—.
    """
    review = use_case.execute(execution_id)
    return PullRequestReviewResponse.from_entity(review)
