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

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.ports.llm_provider import LLMProvider
from app.domain.ports.role_agent import RoleAgent, RoleAgentContext, RoleAgentError, SecurityVerdict
from app.domain.services import output_safety, role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError

logger = get_logger(__name__)

#: Tope del extracto de la respuesta cruda que se registra en el log cuando el
#: veredicto no se puede leer. Nunca el contenido completo, y siempre redactado
#: antes de cortar (mismo criterio que `output_safety`): un veredicto ilegible
#: podría estar ilegible precisamente porque el modelo citó un secreto del diff.
MAX_LOGGED_CONTENT_CHARS = 500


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
            # Se deja un extracto acotado y redactado en el log: sin esto, el
            # motivo concreto (JSON inválido, fences, schema incorrecto) no
            # queda en ningún sitio diagnosticable.
            logger.warning(
                "seguridad_veredicto_no_legible",
                motivo=str(exc),
                contenido=output_safety.redact(resultado.content)[:MAX_LOGGED_CONTENT_CHARS],
            )
            raise RoleAgentError(f"El veredicto de seguridad no es legible: {exc}") from exc
