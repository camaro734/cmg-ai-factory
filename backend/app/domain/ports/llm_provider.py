"""Puerto de proveedor de modelos de lenguaje.

Una única interfaz para OpenAI, Claude y Kimi: la aplicación no debe saber cuál
está detrás. Los adaptadores viven en app/infrastructure/llm/ y hoy son stubs.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True, slots=True)
class CompletionResult:
    content: str
    model: str
    input_tokens: int
    output_tokens: int


class LLMProvider(ABC):
    """Contrato mínimo que debe cumplir cualquier proveedor de LLM."""

    name: str

    @abstractmethod
    async def complete(
        self,
        messages: list[Message],
        *,
        model: str,
        max_tokens: int = 4096,
    ) -> CompletionResult: ...
