"""Agente CTO: descompone una petición ambigua en tareas concretas.

Es el único agente de rol cuyo contrato de salida se valida con **pydantic** y
admite **un reintento**: el modelo debe devolver un JSON con la forma exacta de
`_BreakdownModel`. Si el primer intento no valida, se le pide una vez más,
recordándole el formato; si el segundo tampoco valida, se lanza `RoleAgentError`
y **nunca** se devuelve una salida a medias.

La descomposición no fija el riesgo definitivo de nada: cada tarea que produce
vuelve a pasar por el planner determinista y sus `planning_rules` (ver ADR 0013).
`estimated_risk` es solo la opinión del CTO, útil para ordenar y priorizar.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError
from app.domain.ports.llm_provider import (
    CompletionResult,
    LLMProvider,
    LLMProviderError,
    Message,
)
from app.domain.ports.role_agent import (
    ProposedTask,
    RefinementAnswer,
    RefinementKind,
    RefinementQuestion,
    RequestRefinement,
    RequestRefiner,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
    TaskBreakdown,
    TaskType,
)
from app.domain.services import role_agent_rules

logger = get_logger(__name__)

_CORRECCION = (
    "Tu respuesta anterior no era un JSON válido con la forma pedida. Responde "
    "EXCLUSIVAMENTE con el objeto JSON, sin texto antes ni después."
)


class _ProposedTaskModel(BaseModel):
    """Esquema de una tarea tal y como la devuelve el modelo. Estricto."""

    model_config = ConfigDict(extra="forbid")

    project: ProjectKey
    type: TaskType
    estimated_risk: RiskLevel
    description: str
    # Estimación opcional del CTO de si la tarea es visual (ADR 0019). Informativa:
    # el planner determinista la re-evalúa. Ausente por defecto para no romper la
    # compatibilidad con salidas del modelo que no la incluyan.
    visual: bool = False
    # Estimación opcional de si la tarea merece investigación previa (ADR 0020).
    # Mismo contrato que `visual`: informativa y ausente por defecto.
    research: bool = False


class _BreakdownModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tasks: list[_ProposedTaskModel]


class _RefinementQuestionModel(BaseModel):
    """Una pregunta de clarificación tal y como la devuelve el modelo."""

    model_config = ConfigDict(extra="forbid")

    question: str
    options: list[str] = []


class _RefinementModel(BaseModel):
    """Esquema del análisis de una petición. Los campos por salida se validan
    después, al traducirlo al contrato del dominio (`RequestRefinement`)."""

    model_config = ConfigDict(extra="forbid")

    outcome: RefinementKind
    refined_description: str | None = None
    questions: list[_RefinementQuestionModel] = []
    reason: str | None = None


class TaskDecomposerAgent(RoleAgent[TaskBreakdown], RequestRefiner):
    """CTO: refina una petición y la descompone en tareas concretas.

    Reúne las dos capacidades del CTO sobre un mismo `LLMProvider` y prompt de
    sistema: `refine` (análisis previo al planner, ver ADR 0013) y `run` (la
    descomposición). Ambas siguen el mismo patrón de validación con pydantic y un
    único reintento; ninguna acepta una salida que no valide.
    """

    role = AgentRole.CTO

    def __init__(self, provider: LLMProvider, *, model: str, system_prompt: str) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt

    async def run(self, context: RoleAgentContext) -> TaskBreakdown:
        mensajes = role_agent_rules.build_cto_messages(self._system_prompt, context)

        resultado = await self._complete(mensajes, model=self._model)
        breakdown = self._try_parse(resultado.content)
        if breakdown is not None:
            return breakdown

        # Un único reintento, recordándole el formato.
        logger.info("cto_reintento_json", work_request_id=context.request.id)
        reintento = [*mensajes, Message(role="user", content=_CORRECCION)]
        resultado = await self._complete(reintento, model=self._model)
        breakdown = self._try_parse(resultado.content)
        if breakdown is not None:
            return breakdown

        raise RoleAgentError("El CTO no ha devuelto una descomposición válida tras el reintento.")

    async def refine(
        self,
        context: RoleAgentContext,
        *,
        previous_answers: tuple[RefinementAnswer, ...] = (),
        project_briefing: str | None = None,
    ) -> RequestRefinement:
        mensajes = role_agent_rules.build_refine_messages(
            self._system_prompt,
            context,
            previous_answers=previous_answers,
            project_briefing=project_briefing,
        )

        resultado = await self._complete(mensajes, model=self._model)
        refinamiento = self._try_parse_refinement(resultado.content)
        if refinamiento is not None:
            return refinamiento

        # Mismo patrón que la descomposición: un único reintento con el recordatorio.
        logger.info("cto_reintento_refinamiento_json", work_request_id=context.request.id)
        reintento = [*mensajes, Message(role="user", content=_CORRECCION)]
        resultado = await self._complete(reintento, model=self._model)
        refinamiento = self._try_parse_refinement(resultado.content)
        if refinamiento is not None:
            return refinamiento

        raise RoleAgentError("El CTO no ha devuelto un refinamiento válido tras el reintento.")

    def _try_parse_refinement(self, content: str) -> RequestRefinement | None:
        """Valida el JSON del refinamiento y lo traduce al contrato del dominio.

        Devuelve `None` —para reintentar o rendirse— si el modelo no produjo algo
        válido, incluida una salida que mezcle campos de dos desenlaces distintos
        (p. ej. una `clear` sin reformulación): esas incoherencias las rechaza la
        invariante de `RequestRefinement`, y aquí cuentan como salida inválida.
        """
        try:
            modelo = _RefinementModel.model_validate_json(
                role_agent_rules.extract_json_object(content)
            )
        except ValidationError:
            return None

        try:
            preguntas = tuple(
                RefinementQuestion(
                    question=pregunta.question,
                    # Se descartan opciones en blanco: son sugerencias, no un
                    # contrato, y una vacía solo ensuciaría la interfaz.
                    options=tuple(o for o in pregunta.options if o.strip()),
                )
                for pregunta in modelo.questions
            )
            return RequestRefinement(
                kind=modelo.outcome,
                # Una cadena vacía equivale a "sin reformulación/motivo": así una
                # `questions` que traiga `refined_description: ""` no se toma por
                # una reformulación real y la invariante del dominio la acepta.
                refined_description=(modelo.refined_description or None),
                questions=preguntas,
                reason=(modelo.reason or None),
            )
        except DomainValidationError:
            return None

    def _try_parse(self, content: str) -> TaskBreakdown | None:
        """Valida el JSON con pydantic y lo traduce al contrato del dominio.

        Devuelve `None` —para que quien llama decida reintentar o rendirse— si el
        modelo no ha producido algo válido, incluida una lista de tareas vacía o
        una que viole las invariantes del dominio (p. ej. riesgo 'blocked').
        """
        try:
            modelo = _BreakdownModel.model_validate_json(
                role_agent_rules.extract_json_object(content)
            )
        except ValidationError:
            return None

        try:
            tareas = tuple(
                ProposedTask(
                    project=t.project,
                    type=t.type,
                    estimated_risk=t.estimated_risk,
                    description=t.description,
                    visual=t.visual,
                    research=t.research,
                )
                for t in modelo.tasks
            )
            return TaskBreakdown(tasks=tareas)
        except DomainValidationError:
            # Una invariante del dominio violada (lista vacía, riesgo 'blocked'...)
            # también cuenta como salida no válida: se reintenta o se rinde.
            return None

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
            logger.warning("cto_proveedor_fallido", motivo=str(exc))
            raise RoleAgentError(f"El CTO no ha podido hablar con su proveedor LLM: {exc}") from exc
