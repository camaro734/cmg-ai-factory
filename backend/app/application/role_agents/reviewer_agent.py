"""Agente revisor: redacta el informe markdown de una entrega.

Recibe el diff y el resultado de las verificaciones y devuelve un `ReviewReport`
con el markdown destinado a `reports/` y a la ejecución persistida. El markdown
se redacta antes de convertirse en artefacto (ver `parse_reviewer_report`): no
puede arrastrar un secreto ni una ruta absoluta copiados del diff.
"""

from __future__ import annotations

from app.domain.entities.agent import AgentRole
from app.domain.ports.llm_provider import LLMProvider
from app.domain.ports.role_agent import ReviewReport, RoleAgent, RoleAgentContext, RoleAgentError
from app.domain.services import role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError


class ReportWriterAgent(RoleAgent[ReviewReport]):
    """Revisor: redacta el informe markdown a partir del diff y las verificaciones."""

    role = AgentRole.REVIEWER

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> ReviewReport:
        mensajes = role_agent_rules.build_reviewer_messages(self._system_prompt, context)
        resultado = await self._provider.complete(mensajes, model=self._model)
        try:
            return role_agent_rules.parse_reviewer_report(resultado.content)
        except RoleAgentParseError as exc:
            raise RoleAgentError(f"El revisor no ha producido un informe válido: {exc}") from exc
