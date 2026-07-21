"""Agente de seguridad: revisa un diff y emite un veredicto vinculante.

Recibe el diff de un workspace y devuelve `approve` o `veto` con hallazgos
tipados (secretos expuestos, accesos a producción, comandos destructivos, fugas
por el canal de error). **Un veto es vinculante**: quien lo recibe no continúa la
entrega.

Falla cerrado a propósito: si el proveedor devuelve algo que no se puede leer, se
lanza `RoleAgentError` en vez de aprobar por defecto. No hay reintento —a
diferencia del CTO—: ante seguridad, una respuesta ambigua es un bloqueo, no una
segunda oportunidad.
"""

from __future__ import annotations

from app.domain.entities.agent import AgentRole
from app.domain.ports.llm_provider import LLMProvider
from app.domain.ports.role_agent import RoleAgent, RoleAgentContext, RoleAgentError, SecurityVerdict
from app.domain.services import role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError


class SecurityReviewerAgent(RoleAgent[SecurityVerdict]):
    """Seguridad: veredicto approve/veto sobre un diff, con hallazgos tipados."""

    role = AgentRole.SECURITY

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> SecurityVerdict:
        mensajes = role_agent_rules.build_security_messages(self._system_prompt, context)
        resultado = await self._provider.complete(mensajes, model=self._model)
        try:
            return role_agent_rules.parse_security_verdict(resultado.content)
        except RoleAgentParseError as exc:
            # Fallo cerrado: una respuesta ilegible no se degrada a 'approve'.
            raise RoleAgentError(f"El veredicto de seguridad no es legible: {exc}") from exc
