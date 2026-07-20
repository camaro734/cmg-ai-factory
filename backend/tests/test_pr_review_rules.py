"""Reglas puras de la revisión automática de Pull Requests (IA)."""

from __future__ import annotations

import json

import pytest

from app.domain.entities.pr_review import PullRequestReviewInput, PullRequestReviewVerdict
from app.domain.exceptions import DomainValidationError
from app.domain.services import pr_review_rules


def _entrada(diff: str = "diff --git a/a.py b/a.py\n+print('hola')\n") -> PullRequestReviewInput:
    return PullRequestReviewInput(
        title="[AI] Cambios de la ejecución exec--prueba--0123456789ab",
        description="Pull Request abierto automáticamente por CMG AI Factory.",
        changed_files=("a.py",),
        diff=diff,
    )


def test_build_messages_incluye_titulo_archivos_y_diff() -> None:
    mensajes = pr_review_rules.build_messages(_entrada())

    assert mensajes[0].role == "system"
    assert mensajes[1].role == "user"
    assert "[AI] Cambios de la ejecución" in mensajes[1].content
    assert "a.py" in mensajes[1].content
    assert "print('hola')" in mensajes[1].content


def test_build_messages_redacta_secretos_del_diff() -> None:
    entrada = _entrada(diff="+API_KEY=sk-abcdefghijklmnopqrst\n")

    mensajes = pr_review_rules.build_messages(entrada)

    assert "sk-abcdefghijklmnopqrst" not in mensajes[1].content
    assert "<redactado>" in mensajes[1].content


def test_build_messages_recorta_un_diff_enorme() -> None:
    entrada = _entrada(diff="+x\n" * 20_000)

    mensajes = pr_review_rules.build_messages(entrada)

    assert len(mensajes[1].content) < len(entrada.diff)


def test_parse_review_interpreta_una_respuesta_valida() -> None:
    contenido = json.dumps(
        {
            "summary": "Cambios menores sin riesgos.",
            "risks": ["Falta un caso límite"],
            "recommended_tests": ["pytest -q"],
            "verdict": "comment",
        }
    )

    resumen, riesgos, pruebas, veredicto = pr_review_rules.parse_review(contenido)

    assert resumen == "Cambios menores sin riesgos."
    assert riesgos == ("Falta un caso límite",)
    assert pruebas == ("pytest -q",)
    assert veredicto is PullRequestReviewVerdict.COMMENT


def test_parse_review_acepta_listas_vacias() -> None:
    contenido = json.dumps({"summary": "Sin cambios de riesgo.", "verdict": "approve"})

    resumen, riesgos, pruebas, veredicto = pr_review_rules.parse_review(contenido)

    assert riesgos == ()
    assert pruebas == ()
    assert veredicto is PullRequestReviewVerdict.APPROVE


@pytest.mark.parametrize(
    "contenido",
    [
        "no es json",
        "[]",
        json.dumps({"risks": [], "verdict": "approve"}),  # sin summary
        json.dumps({"summary": "  ", "verdict": "approve"}),  # summary en blanco
        json.dumps({"summary": "ok", "verdict": "fusionar"}),  # veredicto desconocido
        json.dumps({"summary": "ok", "verdict": "approve", "risks": "no es una lista"}),
    ],
)
def test_parse_review_rechaza_respuestas_mal_formadas(contenido: str) -> None:
    with pytest.raises(pr_review_rules.PullRequestReviewParseError):
        pr_review_rules.parse_review(contenido)


def test_pull_request_review_input_rechaza_titulo_vacio() -> None:
    with pytest.raises(DomainValidationError):
        PullRequestReviewInput(title="  ", description="", changed_files=(), diff="")


def test_pull_request_review_input_rechaza_ruta_absoluta() -> None:
    with pytest.raises(DomainValidationError):
        PullRequestReviewInput(title="t", description="", changed_files=("/etc/passwd",), diff="")
