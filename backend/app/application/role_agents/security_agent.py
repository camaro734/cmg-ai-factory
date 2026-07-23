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
from app.domain.ports.llm_provider import (
    CompletionResult,
    LLMProvider,
    LLMProviderError,
    Message,
)
from app.domain.ports.role_agent import (
    BlockedPlanContext,
    BlockResolution,
    BlockResolver,
    ResearchAuditor,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
    SecurityVerdict,
)
from app.domain.services import output_safety, role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError

logger = get_logger(__name__)

_CORRECCION = (
    "Tu respuesta anterior no era un JSON válido con la forma pedida. Responde "
    "EXCLUSIVAMENTE con el objeto JSON, sin texto antes ni después."
)

#: Tope del extracto de la respuesta cruda que se registra en el log cuando el
#: veredicto no se puede leer. Nunca el contenido completo, y siempre redactado
#: antes de cortar (mismo criterio que `output_safety`): un veredicto ilegible
#: podría estar ilegible precisamente porque el modelo citó un secreto del diff.
MAX_LOGGED_CONTENT_CHARS = 500


class SecurityReviewerAgent(RoleAgent[SecurityVerdict], BlockResolver, ResearchAuditor):
    """Seguridad: veredicto approve/veto sobre un diff, y resolución de bloqueos.

    Reúne tres capacidades sobre el mismo `LLMProvider` y prompt de sistema: `run`
    (el veredicto vinculante, que falla cerrado y sin reintento), `resolve_block`
    (proponer cómo resolver un plan bloqueado, ADR 0016) y `audit_research` (el
    veredicto sobre un informe de investigación, ADR 0020, tan vinculante y tan
    sin reintento como el del diff). La resolución SÍ admite un reintento: es un
    consejo, no un veto, así que una respuesta ilegible se reintenta una vez
    antes de rendirse, como en el CTO.
    """

    role = AgentRole.SECURITY

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> SecurityVerdict:
        mensajes = role_agent_rules.build_security_messages(self._system_prompt, context)
        resultado = await self._complete(mensajes)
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

    async def audit_research(self, context: RoleAgentContext) -> SecurityVerdict:
        """Veredicto sobre un informe de investigación (ADR 0020). Falla cerrado.

        Mismo contrato que `run`: sin reintento, y una respuesta ilegible es un
        `RoleAgentError`, jamás una aprobación por defecto. Un veto por intento
        de inyección o fuente inapropiada detiene el pipeline como cualquiera.
        """
        mensajes = role_agent_rules.build_research_audit_messages(self._system_prompt, context)
        resultado = await self._complete(mensajes)
        try:
            return role_agent_rules.parse_security_verdict(resultado.content)
        except RoleAgentParseError as exc:
            logger.warning(
                "seguridad_auditoria_investigacion_no_legible",
                motivo=str(exc),
                contenido=output_safety.redact(resultado.content)[:MAX_LOGGED_CONTENT_CHARS],
            )
            raise RoleAgentError(
                f"El veredicto sobre el informe de investigación no es legible: {exc}"
            ) from exc

    async def resolve_block(self, context: BlockedPlanContext) -> BlockResolution:
        mensajes = role_agent_rules.build_block_resolution_messages(self._system_prompt, context)
        resultado = await self._complete(mensajes)
        try:
            return role_agent_rules.parse_block_resolution(resultado.content)
        except RoleAgentParseError:
            pass

        # Un único reintento, recordándole el formato (como el CTO).
        logger.info("seguridad_reintento_resolucion", work_request_id=context.request.id)
        reintento = [*mensajes, Message(role="user", content=_CORRECCION)]
        resultado = await self._complete(reintento)
        try:
            return role_agent_rules.parse_block_resolution(resultado.content)
        except RoleAgentParseError as exc:
            raise RoleAgentError(
                f"Seguridad no ha propuesto una resolución válida tras el reintento: {exc}"
            ) from exc

    async def _complete(self, mensajes: list[Message]) -> CompletionResult:
        """Habla con el proveedor traduciendo su fallo al idioma de este agente.

        Un `LLMProviderError` suelto no lo captura nadie aguas arriba: subía
        hasta el guardián genérico del pipeline, que etiquetaba el desenlace
        como fallo de entrega. Envuelto en `RoleAgentError`, la fase de
        seguridad lo persiste como suyo, con el motivo del proveedor intacto.
        """
        try:
            return await self._provider.complete(mensajes, model=self._model)
        except LLMProviderError as exc:
            logger.warning("seguridad_proveedor_fallido", motivo=str(exc))
            raise RoleAgentError(
                f"Seguridad no ha podido hablar con su proveedor LLM: {exc}"
            ) from exc
