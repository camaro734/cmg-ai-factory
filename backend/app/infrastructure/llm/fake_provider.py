"""Implementación simulada de un proveedor de LLM, para pruebas.

No sale a la red, no necesita ninguna clave y no depende de OpenAI: existe
para poder probar la revisión automática de Pull Requests de punta a punta
—prompt, análisis de la respuesta, guardado en el registro— sin hablar con
ningún servicio externo. `OpenAIProviderStub` (en `stubs.py`) sigue siendo el
adaptador por defecto cuando la revisión automática no está activada: lanza en
lugar de fingir una respuesta. Esta clase es la contraria — finge una
respuesta a propósito, para las pruebas que sí quieren ejercitar el caso de
uso completo.
"""

from __future__ import annotations

import json

from app.domain.ports.llm_provider import CompletionResult, LLMProvider, Message


def default_review_payload(verdict: str = "comment") -> str:
    """JSON de una revisión mínima y válida, con el veredicto indicado."""
    return json.dumps(
        {
            "summary": "Revisión simulada: cambios sin riesgos evidentes.",
            "risks": [],
            "recommended_tests": ["Ejecutar la batería de pruebas del proyecto."],
            "verdict": verdict,
        }
    )


class FakeLLMProvider(LLMProvider):
    """Adaptador simulado. Devuelve siempre `response_content`, sin red.

    Guarda los mensajes recibidos en `received_messages`, para que una prueba
    pueda comprobar qué se le pidió al modelo sin tener que parsear un prompt.
    """

    name = "fake"

    def __init__(self, response_content: str | None = None) -> None:
        self._response_content = response_content or default_review_payload()
        self.received_messages: list[list[Message]] = []

    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult:
        self.received_messages.append(messages)
        return CompletionResult(
            content=self._response_content,
            model=model,
            input_tokens=0,
            output_tokens=0,
        )
