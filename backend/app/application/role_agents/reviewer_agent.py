"""Agente revisor: redacta el informe markdown de una entrega.

Recibe el diff y el resultado de las verificaciones y devuelve un `ReviewReport`
con el markdown destinado a `reports/` y a la ejecución persistida. El markdown
se redacta antes de convertirse en artefacto (ver `parse_reviewer_report`): no
puede arrastrar un secreto ni una ruta absoluta copiados del diff.
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.ports.llm_provider import (
    CompletionResult,
    LLMProvider,
    LLMProviderError,
    Message,
)
from app.domain.ports.role_agent import ReviewReport, RoleAgent, RoleAgentContext, RoleAgentError
from app.domain.services import role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError

logger = get_logger(__name__)


class ReportWriterAgent(RoleAgent[ReviewReport]):
    """Revisor: redacta el informe markdown a partir del diff y las verificaciones."""

    role = AgentRole.REVIEWER

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> ReviewReport:
        mensajes = role_agent_rules.build_reviewer_messages(self._system_prompt, context)
        resultado = await self._complete(mensajes, model=self._model)
        try:
            return role_agent_rules.parse_reviewer_report(resultado.content)
        except RoleAgentParseError as exc:
            raise RoleAgentError(f"El revisor no ha producido un informe válido: {exc}") from exc

    async def _complete(self, mensajes: list[Message], **kwargs: object) -> CompletionResult:
        """Habla con el proveedor traduciendo su fallo al idioma de este agente.

        Mismo criterio que el agente de seguridad: un `LLMProviderError` suelto
        no lo captura nadie aguas arriba y subía hasta el guardián genérico del
        pipeline como "fallo inesperado" (pasó el 2026-08-06 con el revisor en
        Gemini). Envuelto en `RoleAgentError`, la fase lo persiste como suyo,
        con el motivo del proveedor intacto.
        """
        try:
            return await self._provider.complete(mensajes, **kwargs)  # type: ignore[arg-type]
        except LLMProviderError as exc:
            logger.warning("revisor_proveedor_fallido", motivo=str(exc))
            raise RoleAgentError(
                f"El revisor no ha podido hablar con su proveedor LLM: {exc}"
            ) from exc
