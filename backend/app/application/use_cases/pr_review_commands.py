"""Caso de uso: generar la revisión automática de un Pull Request (IA).

Se ejecuta **después** de que la Entrega abra el Pull Request con éxito (ver
`delivery_commands.PublishExecution`). No aprueba, no fusiona y no modifica
código: solo pide al proveedor de LLM una revisión estructurada —resumen,
riesgos, pruebas recomendadas y veredicto— y la guarda asociada a la
ejecución, para mostrarla después en el panel. No publica nada en GitHub.

Un fallo aquí (proveedor no configurado, red caída, respuesta no reconocible)
no debe impedir que la Entrega, ya completada, se considere un éxito: quien
llama decide cómo comunicarlo, normalmente como un aviso.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.logging import get_logger
from app.domain.entities.pr_review import PullRequestReview, PullRequestReviewInput
from app.domain.ports.git_provider import PullRequest
from app.domain.ports.llm_provider import LLMProvider
from app.domain.ports.pr_review_registry import (
    PullRequestReviewAlreadyExistsError,
    PullRequestReviewRegistry,
)
from app.domain.services import pr_review_rules

logger = get_logger(__name__)


class GeneratePullRequestReview:
    """Pide la revisión al proveedor de LLM y la guarda asociada a la ejecución."""

    def __init__(
        self,
        provider: LLMProvider,
        registry: PullRequestReviewRegistry,
        *,
        model: str,
    ) -> None:
        self._provider = provider
        self._registry = registry
        self._model = model

    async def execute(
        self,
        *,
        execution_id: str,
        pull_request: PullRequest,
        review_input: PullRequestReviewInput,
    ) -> PullRequestReview:
        mensajes = pr_review_rules.build_messages(review_input)
        resultado = await self._provider.complete(mensajes, model=self._model)
        resumen, riesgos, pruebas, veredicto = pr_review_rules.parse_review(resultado.content)

        revision = PullRequestReview(
            execution_id=execution_id,
            pull_request_number=pull_request.number,
            pull_request_url=pull_request.url,
            model=resultado.model,
            verdict=veredicto,
            summary=resumen,
            created_at=datetime.now(UTC),
            risks=riesgos,
            recommended_tests=pruebas,
        )

        try:
            self._registry.save_new(revision)
        except PullRequestReviewAlreadyExistsError:
            # Una entrega repetida sobre la misma ejecución sustituye la
            # revisión anterior: es la del último Pull Request abierto.
            self._registry.update(revision)

        logger.info(
            "revision_pr_generada",
            execution_id=execution_id,
            pull_request_number=pull_request.number,
            verdict=revision.verdict.value,
        )
        return revision
