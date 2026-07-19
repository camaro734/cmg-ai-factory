"""Reglas puras de la revisión automática de Pull Requests (IA).

Sin E/S, sin subprocesos, sin reloj: construir el prompt que se envía al
proveedor de LLM y analizar su respuesta. Todo lo que decide qué se le pide al
modelo y cómo se interpreta lo que devuelve vive aquí, para poder probarlo
exhaustivamente sin hablar con OpenAI.

El diff se redacta (`domain/services/output_safety.redact`) y se recorta antes
de incluirse en el prompt: el mismo criterio de defensa en profundidad que ya
aplica la salida de un comando, por si un agente hubiera dejado un secreto en
el propio contenido del cambio.
"""

from __future__ import annotations

import json

from app.domain.entities.pr_review import (
    MAX_ITEM_LENGTH,
    MAX_ITEMS,
    MAX_SUMMARY_LENGTH,
    PullRequestReviewInput,
    PullRequestReviewVerdict,
)
from app.domain.exceptions import DomainValidationError
from app.domain.ports.llm_provider import Message
from app.domain.services import output_safety

#: Tope de caracteres del diff que se envía al modelo. Más pequeño que el tope
#: de `PullRequestReviewInput`: uno acota lo que puede *contener* la entrada,
#: este acota lo que de verdad hace falta gastar en tokens para revisarla.
MAX_DIFF_CHARS_FOR_PROMPT = 12_000

SYSTEM_PROMPT = (
    "Eres un revisor automático de Pull Requests para CMG Hidráulica. Se te "
    "da el título, la descripción, la lista de archivos cambiados y el diff "
    "de un Pull Request generado por un agente de IA. Tu única salida es una "
    "revisión ESTRUCTURADA en JSON, sin texto adicional antes ni después. No "
    "apruebas fusiones, no ejecutas código, no modificas nada y no publicas "
    "nada en GitHub: tu recomendación la lee una persona antes de decidir.\n\n"
    "Responde EXCLUSIVAMENTE con un objeto JSON con esta forma exacta:\n"
    '{"summary": "resumen breve de los cambios", '
    '"risks": ["riesgo detectado", ...], '
    '"recommended_tests": ["prueba recomendada", ...], '
    '"verdict": "approve" | "comment" | "request_changes"}\n\n'
    "'verdict' debe ser EXACTAMENTE uno de esos tres valores textuales. Si no "
    "detectas riesgos, devuelve una lista vacía en 'risks'. No inventes "
    "archivos, funciones ni líneas que no aparezcan en el diff."
)


class PullRequestReviewParseError(DomainValidationError):
    """La respuesta del proveedor de LLM no es una revisión estructurada válida."""


def build_messages(review_input: PullRequestReviewInput) -> list[Message]:
    """Construye el prompt determinista a partir de la entrada de la revisión."""
    diff_acotado, _ = output_safety.truncate_head_and_tail(
        output_safety.redact(review_input.diff), MAX_DIFF_CHARS_FOR_PROMPT
    )
    archivos = (
        "\n".join(f"- {ruta}" for ruta in review_input.changed_files)
        or "(el Pull Request no declara archivos cambiados)"
    )
    user_prompt = (
        f"Título del Pull Request:\n{review_input.title}\n\n"
        f"Descripción:\n{review_input.description}\n\n"
        f"Archivos cambiados:\n{archivos}\n\n"
        f"Diff:\n{diff_acotado}"
    )
    return [
        Message(role="system", content=SYSTEM_PROMPT),
        Message(role="user", content=user_prompt),
    ]


def parse_review(
    content: str,
) -> tuple[str, tuple[str, ...], tuple[str, ...], PullRequestReviewVerdict]:
    """Interpreta la respuesta del modelo. Lanza `PullRequestReviewParseError`
    si no tiene la forma esperada: un objeto JSON con resumen, riesgos, pruebas
    recomendadas y un veredicto de un conjunto cerrado.

    Devuelve `(summary, risks, recommended_tests, verdict)`.
    """
    try:
        datos = json.loads(content)
    except json.JSONDecodeError as exc:
        raise PullRequestReviewParseError(
            "La respuesta del proveedor de LLM no es JSON válido."
        ) from exc

    if not isinstance(datos, dict):
        raise PullRequestReviewParseError("La respuesta del proveedor de LLM no es un objeto JSON.")

    resumen_bruto = datos.get("summary")
    if not isinstance(resumen_bruto, str) or not resumen_bruto.strip():
        raise PullRequestReviewParseError("La revisión no incluye un resumen.")
    resumen = resumen_bruto.strip()[:MAX_SUMMARY_LENGTH]

    riesgos = _string_list(datos.get("risks"), "risks")
    pruebas = _string_list(datos.get("recommended_tests"), "recommended_tests")

    veredicto_bruto = datos.get("verdict")
    try:
        veredicto = PullRequestReviewVerdict(str(veredicto_bruto))
    except ValueError as exc:
        raise PullRequestReviewParseError(
            "La revisión no incluye un veredicto reconocido (approve, comment o request_changes)."
        ) from exc

    return resumen, riesgos, pruebas, veredicto


def _string_list(value: object, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise PullRequestReviewParseError(f"El campo '{field_name}' debe ser una lista.")

    elementos = [
        str(elemento).strip()[:MAX_ITEM_LENGTH] for elemento in value if str(elemento).strip()
    ]
    return tuple(elementos[:MAX_ITEMS])
