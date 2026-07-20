"""Integración: generar y consultar la revisión automática de un Pull Request.

Usa `FakeLLMProvider` (sin red) y `JsonPullRequestReviewRegistry` real sobre
`tmp_path`: ejercita el caso de uso completo, el registro en disco y su
consulta, sin hablar con OpenAI.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.application.use_cases.pr_review_commands import GeneratePullRequestReview
from app.application.use_cases.pr_review_queries import GetPullRequestReview
from app.core.exceptions import NotFoundError
from app.domain.entities.pr_review import PullRequestReviewInput, PullRequestReviewVerdict
from app.domain.ports.git_provider import PullRequest
from app.domain.services.pr_review_rules import PullRequestReviewParseError
from app.infrastructure.llm.fake_provider import FakeLLMProvider, default_review_payload
from app.infrastructure.state.json_pr_review_registry import JsonPullRequestReviewRegistry

EJECUCION = "exec--revision--0123456789ab"


def _pull_request() -> PullRequest:
    return PullRequest(number=7, url="https://example.invalid/pr/7", title="t", branch="ai/x")


def _entrada() -> PullRequestReviewInput:
    return PullRequestReviewInput(
        title="[AI] Cambios de la ejecución exec--revision--0123456789ab",
        description="Pull Request abierto automáticamente por CMG AI Factory.",
        changed_files=("a.py",),
        diff="diff --git a/a.py b/a.py\n+print('hola')\n",
    )


@pytest.mark.anyio
async def test_genera_y_guarda_una_revision(tmp_path: Path) -> None:
    provider = FakeLLMProvider(default_review_payload(verdict="request_changes"))
    registry = JsonPullRequestReviewRegistry(tmp_path / "state" / "pr_reviews")
    caso_de_uso = GeneratePullRequestReview(provider, registry, model="gpt-4o-mini")

    revision = await caso_de_uso.execute(
        execution_id=EJECUCION, pull_request=_pull_request(), review_input=_entrada()
    )

    assert revision.verdict is PullRequestReviewVerdict.REQUEST_CHANGES
    assert revision.pull_request_number == 7
    assert revision.execution_id == EJECUCION
    assert len(provider.received_messages) == 1

    consulta = GetPullRequestReview(registry)
    guardada = consulta.execute(EJECUCION)
    assert guardada.summary == revision.summary
    assert guardada.verdict is PullRequestReviewVerdict.REQUEST_CHANGES


@pytest.mark.anyio
async def test_una_entrega_repetida_sustituye_la_revision_anterior(tmp_path: Path) -> None:
    registry = JsonPullRequestReviewRegistry(tmp_path / "state" / "pr_reviews")
    caso_de_uso = GeneratePullRequestReview(
        FakeLLMProvider(default_review_payload(verdict="approve")),
        registry,
        model="gpt-4o-mini",
    )
    await caso_de_uso.execute(
        execution_id=EJECUCION, pull_request=_pull_request(), review_input=_entrada()
    )

    caso_de_uso_2 = GeneratePullRequestReview(
        FakeLLMProvider(default_review_payload(verdict="request_changes")),
        registry,
        model="gpt-4o-mini",
    )
    segunda = await caso_de_uso_2.execute(
        execution_id=EJECUCION, pull_request=_pull_request(), review_input=_entrada()
    )

    assert segunda.verdict is PullRequestReviewVerdict.REQUEST_CHANGES
    assert GetPullRequestReview(registry).execute(EJECUCION).verdict is (
        PullRequestReviewVerdict.REQUEST_CHANGES
    )


@pytest.mark.anyio
async def test_una_respuesta_mal_formada_no_se_guarda(tmp_path: Path) -> None:
    provider = FakeLLMProvider("esto no es json")
    registry = JsonPullRequestReviewRegistry(tmp_path / "state" / "pr_reviews")
    caso_de_uso = GeneratePullRequestReview(provider, registry, model="gpt-4o-mini")

    with pytest.raises(PullRequestReviewParseError):
        await caso_de_uso.execute(
            execution_id=EJECUCION, pull_request=_pull_request(), review_input=_entrada()
        )

    with pytest.raises(NotFoundError):
        GetPullRequestReview(registry).execute(EJECUCION)


def test_get_pull_request_review_404_si_no_existe(tmp_path: Path) -> None:
    registry = JsonPullRequestReviewRegistry(tmp_path / "state" / "pr_reviews")

    with pytest.raises(NotFoundError):
        GetPullRequestReview(registry).execute(EJECUCION)


def test_get_pull_request_review_404_con_id_mal_formado(tmp_path: Path) -> None:
    registry = JsonPullRequestReviewRegistry(tmp_path / "state" / "pr_reviews")

    with pytest.raises(NotFoundError):
        GetPullRequestReview(registry).execute("no-es-un-execution-id")


def test_el_registro_no_guarda_el_diff_ni_los_archivos(tmp_path: Path) -> None:
    """El fichero en disco solo lleva el veredicto: nunca la entrada del modelo."""
    root = tmp_path / "state" / "pr_reviews"
    registry = JsonPullRequestReviewRegistry(root)
    provider = FakeLLMProvider(default_review_payload())

    import asyncio

    asyncio.run(
        GeneratePullRequestReview(provider, registry, model="gpt-4o-mini").execute(
            execution_id=EJECUCION, pull_request=_pull_request(), review_input=_entrada()
        )
    )

    contenido = json.loads((root / f"{EJECUCION}.json").read_text(encoding="utf-8"))
    assert "diff" not in contenido
    assert "changed_files" not in contenido
    assert "print('hola')" not in json.dumps(contenido)
