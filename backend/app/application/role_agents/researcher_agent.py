"""Agente Investigador: produce el informe de investigación previa (ADR 0020).

Es un agente de rol sobre LLM (ADR 0013): recibe la descripción de la tarea (y,
al iterar, el informe anterior y el feedback de la persona) y devuelve un
`ResearchReport` estructurado — nada de prosa libre—. No escribe código ni
ficheros del proyecto; sus únicas ventanas al mundo son un `LLMProvider` y el
puerto de búsqueda web (`WebSearch`), de solo lectura.

Trabaja en dos pasos: primero pide al modelo las consultas de búsqueda (acotadas
por `max_queries`), después ejecuta las búsquedas por el puerto, **sanea** cada
resultado (`research_safety`) y pide el informe final validándolo con pydantic,
con **un reintento** como el CTO. Sin credencial de búsqueda
(`WebSearchUnavailableError`), degrada a conocimiento del modelo y lo declara en
las limitaciones del informe — nunca lo oculta.

`used_web_search` y `queries_used` los fija ESTE agente con lo que de verdad
ejecutó: el modelo no puede atribuirse búsquedas que no ocurrieron.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.domain.exceptions import DomainValidationError
from app.domain.ports.llm_provider import LLMProvider, LLMProviderError, Message
from app.domain.ports.role_agent import (
    DiscardedReference,
    ResearchFinding,
    ResearchInvestigator,
    ResearchReport,
    RoleAgent,
    RoleAgentContext,
    RoleAgentError,
)
from app.domain.ports.web_search import WebSearch, WebSearchError, WebSearchUnavailableError
from app.domain.services import research_safety, role_agent_rules
from app.domain.services.role_agent_rules import RoleAgentParseError

logger = get_logger(__name__)

_CORRECCION = (
    "Tu respuesta anterior no era un JSON válido con la forma pedida. Responde "
    "EXCLUSIVAMENTE con el objeto JSON, sin texto antes ni después."
)

#: Resultados que se piden por consulta. Tres por búsqueda dan variedad de
#: fuentes sin inflar el prompt del informe.
RESULTS_PER_QUERY = 3

#: Tope de hallazgos, recomendaciones, riesgos y descartes que se aceptan del
#: modelo. Más no es un informe: es ruido, y todo esto acaba en un prompt.
MAX_REPORT_ITEMS = 12

SIN_CREDENCIAL = (
    "No hay credencial de búsqueda web configurada: el informe se basa solo en "
    "el conocimiento del modelo y la documentación interna."
)


class _FindingModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str
    relevance: str
    source_url: str | None = None


class _DiscardedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str
    reason: str


class _ReportModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    findings: list[_FindingModel] = []
    recommendations: list[str] = []
    risks: list[str] = []
    discarded: list[_DiscardedModel] = []
    limitations: str | None = None


class ResearchAnalystAgent(RoleAgent[ResearchReport], ResearchInvestigator):
    """Investigador: informe estructurado con búsqueda web acotada y saneada.

    `run` (contrato `RoleAgent`) es la investigación inicial sin feedback;
    `investigate` (contrato `ResearchInvestigator`) añade el feedback de "pedir
    más" y el informe anterior. Ambos comparten proveedor, prompt de sistema y el
    patrón de validación pydantic con un único reintento.
    """

    role = AgentRole.RESEARCHER

    def __init__(
        self,
        provider: LLMProvider,
        *,
        model: str,
        system_prompt: str,
        web_search: WebSearch,
        max_queries: int,
    ) -> None:
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt
        self._web_search = web_search
        self._max_queries = max_queries

    async def run(self, context: RoleAgentContext) -> ResearchReport:
        return await self.investigate(context)

    async def investigate(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None = None,
        previous_report: str | None = None,
        project_briefing: str | None = None,
        internal_docs: str | None = None,
    ) -> ResearchReport:
        resultados, consultas_ejecutadas, sin_busqueda = await self._gather_search_results(
            context,
            feedback=feedback,
            previous_report=previous_report,
            project_briefing=project_briefing,
            internal_docs=internal_docs,
        )

        mensajes = role_agent_rules.build_researcher_report_messages(
            self._system_prompt,
            context,
            search_results=resultados,
            feedback=feedback,
            previous_report=previous_report,
            project_briefing=project_briefing,
            internal_docs=internal_docs,
        )

        informe = self._try_parse_report(
            await self._complete(mensajes),
            queries_used=consultas_ejecutadas,
            degraded=sin_busqueda,
        )
        if informe is not None:
            return informe

        logger.info("investigador_reintento_json", work_request_id=context.request.id)
        reintento = [*mensajes, Message(role="user", content=_CORRECCION)]
        informe = self._try_parse_report(
            await self._complete(reintento),
            queries_used=consultas_ejecutadas,
            degraded=sin_busqueda,
        )
        if informe is not None:
            return informe

        raise RoleAgentError("El investigador no ha producido un informe válido tras el reintento.")

    # --- Búsqueda web (acotada, saneada, degradable) -------------------------

    async def _gather_search_results(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None,
        previous_report: str | None,
        project_briefing: str | None,
        internal_docs: str | None,
    ) -> tuple[str | None, int, bool]:
        """`(texto saneado de resultados | None, consultas ejecutadas, degradado)`.

        `degradado` es True solo cuando NO HAY credencial de búsqueda: es lo que
        el informe debe declarar. Un fallo puntual de una consulta se tolera (se
        sigue con el resto); un fallo del paso de consultas se registra y se
        continúa sin web, sin ocultarlo en el log.
        """
        consultas = await self._propose_queries(
            context,
            feedback=feedback,
            previous_report=previous_report,
            project_briefing=project_briefing,
            internal_docs=internal_docs,
        )
        if not consultas:
            return None, 0, False

        bloques: list[str] = []
        ejecutadas = 0
        for consulta in consultas:
            try:
                resultados = await self._web_search.search(consulta, max_results=RESULTS_PER_QUERY)
            except WebSearchUnavailableError:
                logger.info("investigador_sin_credencial_de_busqueda")
                return None, 0, True
            except WebSearchError as exc:
                logger.warning("investigador_busqueda_fallida", motivo=str(exc))
                continue

            ejecutadas += 1
            lineas = [f"CONSULTA: {research_safety.sanitize_external_text(consulta)}"]
            for resultado in resultados:
                url = research_safety.safe_source_url(resultado.url)
                if url is None:
                    continue
                titulo = research_safety.sanitize_external_text(resultado.title, max_chars=200)
                extracto = research_safety.sanitize_external_text(resultado.snippet)
                lineas.append(f"- {titulo} | {url} | {extracto}")
            bloques.append("\n".join(lineas))

        if not ejecutadas:
            return None, 0, False
        return "\n\n".join(bloques), ejecutadas, False

    async def _propose_queries(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None,
        previous_report: str | None,
        project_briefing: str | None,
        internal_docs: str | None,
    ) -> tuple[str, ...]:
        """Las consultas que el modelo propone, acotadas. Vacío si no valen.

        Un paso de consultas ilegible tras el reintento NO tumba la
        investigación: se continúa sin web (el informe sigue siendo posible con
        conocimiento del modelo) y queda rastro en el log.
        """
        mensajes = role_agent_rules.build_researcher_queries_messages(
            self._system_prompt,
            context,
            max_queries=self._max_queries,
            feedback=feedback,
            previous_report=previous_report,
            project_briefing=project_briefing,
            internal_docs=internal_docs,
        )
        for intento, actuales in enumerate(
            (mensajes, [*mensajes, Message(role="user", content=_CORRECCION)])
        ):
            contenido = await self._complete(actuales)
            try:
                return role_agent_rules.parse_search_queries(
                    contenido, max_queries=self._max_queries
                )
            except RoleAgentParseError as exc:
                logger.info(
                    "investigador_consultas_no_legibles", intento=intento + 1, motivo=str(exc)
                )
        return ()

    # --- Informe -------------------------------------------------------------

    def _try_parse_report(
        self, content: str, *, queries_used: int, degraded: bool
    ) -> ResearchReport | None:
        """Valida el JSON del informe y lo traduce al contrato, saneando TODO.

        Cada texto pasa por `research_safety.sanitize_external_text` aunque el
        modelo diga que es suyo: pudo copiarlo tal cual de un resultado de
        búsqueda. Las URLs se validan con `safe_source_url`; una inválida se
        descarta a `None` (hallazgo sin fuente), nunca se conserva.
        """
        try:
            modelo = _ReportModel.model_validate_json(role_agent_rules.extract_json_object(content))
        except ValidationError:
            return None

        hallazgos = []
        for h in modelo.findings[:MAX_REPORT_ITEMS]:
            claim = research_safety.sanitize_external_text(h.claim)
            relevancia = research_safety.sanitize_external_text(h.relevance)
            if not claim or not relevancia:
                continue
            hallazgos.append(
                ResearchFinding(
                    claim=claim,
                    relevance=relevancia,
                    source_url=research_safety.safe_source_url(h.source_url),
                )
            )

        limitaciones = (
            research_safety.sanitize_external_text(modelo.limitations)
            if modelo.limitations
            else None
        ) or None
        if degraded:
            limitaciones = (
                f"{limitaciones} {SIN_CREDENCIAL}".strip() if limitaciones else (SIN_CREDENCIAL)
            )

        try:
            return ResearchReport(
                findings=tuple(hallazgos),
                recommendations=tuple(
                    research_safety.sanitize_external_text(r)
                    for r in modelo.recommendations[:MAX_REPORT_ITEMS]
                    if r.strip()
                ),
                risks=tuple(
                    research_safety.sanitize_external_text(r)
                    for r in modelo.risks[:MAX_REPORT_ITEMS]
                    if r.strip()
                ),
                discarded=tuple(
                    DiscardedReference(
                        reference=research_safety.sanitize_external_text(
                            d.reference, max_chars=300
                        ),
                        reason=research_safety.sanitize_external_text(d.reason, max_chars=300),
                    )
                    for d in modelo.discarded[:MAX_REPORT_ITEMS]
                    if d.reference.strip() and d.reason.strip()
                ),
                used_web_search=queries_used > 0,
                queries_used=queries_used,
                limitations=limitaciones,
            )
        except DomainValidationError:
            # Un informe sin un solo hallazgo ni recomendación útil cuenta como
            # salida no válida: se reintenta o se rinde, nunca se acepta vacío.
            return None

    async def _complete(self, mensajes: list[Message]) -> str:
        """Habla con el proveedor traduciendo su fallo al idioma de este agente,
        como hace seguridad: así la fase de investigación persiste el motivo real."""
        try:
            resultado = await self._provider.complete(mensajes, model=self._model)
        except LLMProviderError as exc:
            logger.warning("investigador_proveedor_fallido", motivo=str(exc))
            raise RoleAgentError(
                f"El investigador no ha podido hablar con su proveedor LLM: {exc}"
            ) from exc
        return resultado.content
