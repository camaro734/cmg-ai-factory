"""Agente Diseñador: produce el mockup HTML de una tarea visual (ADR 0019).

Es un agente de rol sobre LLM (ADR 0013): recibe la descripción de la tarea (y,
al iterar, el mockup anterior y el feedback de la persona) y devuelve un
`HtmlMockup` —un único HTML autocontenido ya validado por `mockup_safety`— más
una nota de decisiones de diseño. No escribe código de la aplicación ni toca el
workspace; su única ventana al mundo es un `LLMProvider`.

Como el CTO, valida su salida y **reintenta una vez** ante una respuesta ilegible
—incluido un HTML que no pase la validación de seguridad—; agotado el reintento
lanza `RoleAgentError`. Nunca se acepta un mockup no validado.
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
    HtmlMockup,
    MockupDesigner,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
)
from app.domain.services import output_safety, role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError

logger = get_logger(__name__)

#: Tope de tokens de salida del diseñador. Un mockup HTML autocontenido con su CSS
#: es grande: con el 4096 por defecto la respuesta se recortaba a mitad del
#: `<style>` —sin `</html>` ni el fence de cierre—, y ese HTML truncado se veía en
#: blanco en el iframe. 12k deja sitio de sobra para una página completa; el
#: adaptador de Anthropic ajusta el timeout a este tope (si no, 60 s la cortaban a
#: media generación, ADR 0019).
MOCKUP_MAX_TOKENS = 12_000

_CORRECCION = (
    "Tu respuesta anterior no era un mockup válido: recuerda que debes devolver un "
    "único documento HTML autocontenido, con el CSS inline, SIN <script>, SIN "
    "manejadores on*, y SIN recursos externos (nada de http://, //host, <link>, "
    "<iframe> ni URIs data: ejecutables). Antes del HTML, escribe una nota breve "
    "de tus decisiones de diseño."
)


class MockupDesignerAgent(RoleAgent[HtmlMockup], MockupDesigner):
    """Diseñador: genera y itera el mockup de una tarea visual.

    `run` (contrato `RoleAgent`) es la generación inicial sin feedback; `design`
    (contrato `MockupDesigner`) añade el feedback de cambios y el mockup anterior
    para iterar. Ambos comparten el mismo `LLMProvider`, prompt de sistema y
    patrón de validación con un único reintento.
    """

    role = AgentRole.DESIGNER

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> HtmlMockup:
        return await self.design(context)

    async def design(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None = None,
        previous_html: str | None = None,
        project_briefing: str | None = None,
    ) -> HtmlMockup:
        mensajes = role_agent_rules.build_designer_messages(
            self._system_prompt,
            context,
            feedback=feedback,
            previous_html=previous_html,
            project_briefing=project_briefing,
        )

        mockup, motivo = await self._try_design(mensajes, context.request.id)
        if mockup is not None:
            return mockup

        # Un único reintento, recordándole el formato y las prohibiciones.
        logger.info("disenador_reintento", work_request_id=context.request.id, motivo=motivo)
        reintento = [*mensajes, Message(role="user", content=_CORRECCION)]
        mockup, motivo = await self._try_design(reintento, context.request.id)
        if mockup is not None:
            return mockup

        # El motivo fino (qué regla rechazó el HTML, o que no había HTML) viaja en
        # el error, para que la fase lo persista y sea diagnosticable sin repro.
        raise RoleAgentError(
            f"El diseñador no ha producido un mockup válido tras el reintento: {motivo}"
        )

    async def _try_design(
        self, mensajes: list[Message], work_request_id: str
    ) -> tuple[HtmlMockup | None, str | None]:
        """Pide un mockup y lo valida; `(None, motivo)` si no es utilizable.

        Un HTML que no pasa `mockup_safety` (un `<script>`, un recurso externo)
        cuenta como respuesta inválida, igual que un JSON mal formado en el CTO:
        se reintenta o se rinde, nunca se acepta. El motivo fino y un extracto ya
        redactado y acotado del contenido se registran, como hace seguridad con un
        veredicto ilegible: sin esto, una fase de diseño fallida es opaca.
        """
        resultado = await self._complete(mensajes, model=self._model, max_tokens=MOCKUP_MAX_TOKENS)
        try:
            return role_agent_rules.parse_designer_mockup(resultado.content), None
        except RoleAgentParseError as exc:
            logger.info(
                "disenador_mockup_no_valido",
                work_request_id=work_request_id,
                motivo=str(exc),
                extracto=output_safety.redact(resultado.content)[:500],
            )
            return None, str(exc)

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
            logger.warning("disenador_proveedor_fallido", motivo=str(exc))
            raise RoleAgentError(
                f"El diseñador no ha podido hablar con su proveedor LLM: {exc}"
            ) from exc
