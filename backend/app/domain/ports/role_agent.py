"""Puerto de agente de rol: contexto tipado dentro, resultado tipado fuera.

Un **agente de rol** (CTO, seguridad, revisor) recibe un `RoleAgentContext` —la
petición, el proyecto si se conoce, un diff opcional y los resultados de las
verificaciones— y devuelve un resultado **según su rol**. Nunca texto libre como
contrato entre fases: lo que entra y lo que sale son dataclasses congeladas, del
mismo estilo que el resto del dominio, para que la fase siguiente reciba datos
que puede recorrer, no una cadena que tenga que volver a interpretar.

Restricción de diseño, no negociable: **un agente de rol solo lee su contexto y
devuelve datos.** No modifica ficheros, no ejecuta comandos y no sale a la red
por sí mismo (a lo sumo habla con un `LLMProvider`, que tampoco puede tocar el
disco). Quien escribe código es el `developer` a través del Claude Code Adapter,
que **no** es un agente de rol y no cumple este puerto. Un test estructural
(`test_role_agents_no_side_effects.py`) vigila que esta frontera no se cruce.

Este puerto es **nuevo**: no toca ninguno de los puertos existentes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum

from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.exceptions import AIFactoryError, DomainValidationError

# --- Contexto de entrada ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class VerificationOutcome:
    """Resultado de una verificación ya ejecutada (lint, typecheck, test, build).

    Es un dato de solo lectura para el agente: describe qué se comprobó y si
    pasó, sin dejarle ejecutar nada. `summary` es un texto ya acotado y seguro
    de mostrar (nunca la salida cruda de un proceso).
    """

    name: str
    passed: bool
    summary: str = ""


@dataclass(frozen=True, slots=True)
class RoleAgentContext:
    """Lo único que ve un agente de rol. Todo opcional salvo la petición.

    `project` es `None` cuando todavía no se conoce —el caso del CTO ante una
    petición ambigua, cuyo trabajo es precisamente asignarlo—. `diff` y
    `verifications` los aporta quien invoca al agente (seguridad y revisor los
    necesitan; el CTO no).
    """

    request: WorkRequest
    project: ProjectKey | None = None
    diff: str | None = None
    verifications: tuple[VerificationOutcome, ...] = ()
    #: Resumen ya seguro del diseño aprobado, para que el revisor pueda mencionarlo
    #: ("diseño aprobado en la ronda N", ADR 0019). `None` si la tarea no tuvo fase
    #: de diseño. Vocabulario nuestro, nunca la petición del usuario.
    design_summary: str | None = None
    #: Informe de investigación aprobado, ya renderizado y saneado por
    #: `research_safety` (ADR 0020). Quien construye el prompt lo delimita SIEMPRE
    #: como material externo NO confiable: contiene texto recuperado de internet.
    #: `None` si la tarea no tuvo fase de investigación.
    research_report: str | None = None
    #: Resumen ya seguro de la fase de investigación para el revisor
    #: ("investigación aprobada en la ronda N", ADR 0020). Vocabulario nuestro.
    research_summary: str | None = None


# --- Resultado del CTO: descomposición en tareas concretas ------------------


class TaskType(StrEnum):
    """Tipo de una tarea propuesta. Alimenta el prefijo de rama `ai/<tipo>/...`."""

    FEATURE = "feature"
    FIX = "fix"
    REFACTOR = "refactor"
    DOCS = "docs"
    TEST = "test"
    CHORE = "chore"


@dataclass(frozen=True, slots=True)
class ProposedTask:
    """Una tarea concreta y accionable en la que el CTO descompone la petición.

    `estimated_risk` es **la estimación del CTO**, informativa: el riesgo
    vinculante lo fija después el planner determinista al re-evaluar
    `description` con las mismas `planning_rules` que cualquier otra petición
    (ver ADR 0013). Por eso aquí no se admite `blocked`: bloquear es decisión del
    planner, no una etiqueta que el modelo pueda ponerse a sí mismo.
    """

    project: ProjectKey
    type: TaskType
    estimated_risk: RiskLevel
    description: str
    # Estimación del CTO de si la tarea es visual (interfaz/apariencia, ADR 0019).
    # Informativa, como `estimated_risk`: el planner determinista re-evalúa la
    # descripción y tiene la última palabra sobre `visual`.
    visual: bool = False
    # Estimación del CTO de si la tarea merece investigación previa (ADR 0020).
    # Informativa, con el mismo contrato que `visual`.
    research: bool = False

    def __post_init__(self) -> None:
        if not self.description.strip():
            raise DomainValidationError("Una tarea propuesta necesita una descripción.")
        if self.estimated_risk is RiskLevel.BLOCKED:
            raise DomainValidationError(
                "El CTO no puede estimar 'blocked': bloquear es decisión del planner."
            )


@dataclass(frozen=True, slots=True)
class TaskBreakdown:
    """Descomposición de una petición ambigua en tareas concretas."""

    tasks: tuple[ProposedTask, ...]

    def __post_init__(self) -> None:
        if not self.tasks:
            raise DomainValidationError(
                "La descomposición del CTO debe proponer al menos una tarea."
            )


# --- Refinamiento: análisis del CTO antes de planificar ----------------------
#
# Un paso previo, opcional, al planner: el CTO lee una petición en bruto y, sin
# descomponerla todavía, decide si está lista para planificar, si necesita
# aclaraciones, o si no puede convertirse en tarea. Nunca provoca efectos: como
# el resto de salidas de un agente de rol, es un dato tipado que el cliente
# consume. No sustituye a la descomposición ni al planner determinista: solo
# afina la descripción que después viajará a ambos.

#: Tope de preguntas de clarificación en una ronda de refinamiento. Más de esto
#: deja de ser una aclaración y se vuelve un interrogatorio; el cliente además
#: acota el número de rondas.
MAX_REFINEMENT_QUESTIONS = 4


class RefinementKind(StrEnum):
    """Las tres salidas posibles del análisis de una petición.

    - `CLEAR`: la petición está lista para planificar. Trae una reformulación
      mejorada que el usuario puede aceptar o ignorar.
    - `QUESTIONS`: faltan datos. Trae entre 1 y `MAX_REFINEMENT_QUESTIONS`
      preguntas concretas, cada una con opciones sugeridas cuando aplique.
    - `UNFEASIBLE`: la petición no puede convertirse en tarea (fuera de alcance,
      contradictoria...). Trae la explicación de por qué.
    """

    CLEAR = "clear"
    QUESTIONS = "questions"
    UNFEASIBLE = "unfeasible"


@dataclass(frozen=True, slots=True)
class RefinementQuestion:
    """Una pregunta de clarificación. `options` son sugerencias, no un cierre.

    El cliente muestra las opciones como atajos clicables, pero siempre admite
    texto libre: por eso una lista de opciones vacía es válida (una pregunta
    abierta), y las opciones nunca son un conjunto exhaustivo.
    """

    question: str
    options: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.question.strip():
            raise DomainValidationError("Una pregunta de clarificación no puede estar vacía.")


@dataclass(frozen=True, slots=True)
class RequestRefinement:
    """Resultado tipado del análisis de una petición por el CTO.

    Es una unión etiquetada por `kind`: cada salida usa solo sus campos y deja
    los demás vacíos. La coherencia se valida en construcción, así que una salida
    del modelo que mezcle campos (una `CLEAR` sin reformulación, una `QUESTIONS`
    con más preguntas de la cuenta) se rechaza aquí y cuenta como respuesta no
    válida, igual que en la descomposición.
    """

    kind: RefinementKind
    refined_description: str | None = None
    questions: tuple[RefinementQuestion, ...] = ()
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.kind is RefinementKind.CLEAR:
            if self.refined_description is None or not self.refined_description.strip():
                raise DomainValidationError(
                    "Una petición clara debe traer una reformulación de la descripción."
                )
            if self.questions or self.reason is not None:
                raise DomainValidationError(
                    "Una petición clara no lleva preguntas ni motivo de inviabilidad."
                )
        elif self.kind is RefinementKind.QUESTIONS:
            if not self.questions:
                raise DomainValidationError(
                    "Un refinamiento con dudas necesita al menos una pregunta."
                )
            if len(self.questions) > MAX_REFINEMENT_QUESTIONS:
                raise DomainValidationError(
                    f"Un refinamiento no puede pedir más de {MAX_REFINEMENT_QUESTIONS} preguntas."
                )
            if self.refined_description is not None or self.reason is not None:
                raise DomainValidationError(
                    "Un refinamiento con dudas no lleva reformulación ni motivo de inviabilidad."
                )
        else:  # UNFEASIBLE
            if self.reason is None or not self.reason.strip():
                raise DomainValidationError(
                    "Una petición inviable debe explicar por qué no puede convertirse en tarea."
                )
            if self.refined_description is not None or self.questions:
                raise DomainValidationError(
                    "Una petición inviable no lleva reformulación ni preguntas."
                )


@dataclass(frozen=True, slots=True)
class RefinementAnswer:
    """Una respuesta previa del usuario a una pregunta de clarificación.

    Alimenta la siguiente ronda de refinamiento: el CTO recibe el hilo de
    preguntas y respuestas ya intercambiadas para consolidar la descripción o
    seguir preguntando. El estado de la conversación vive en el cliente; aquí
    solo viaja como dato de entrada.
    """

    question: str
    answer: str

    def __post_init__(self) -> None:
        if not self.question.strip() or not self.answer.strip():
            raise DomainValidationError(
                "Una respuesta de refinamiento necesita pregunta y respuesta."
            )


# --- Resultado de seguridad: veredicto vinculante + hallazgos ---------------


class SecurityDecision(StrEnum):
    APPROVE = "approve"
    VETO = "veto"


class SecurityFindingKind(StrEnum):
    """Familias de riesgo que seguridad busca en un diff. Conjunto cerrado.

    `ERROR_CHANNEL_LEAK` está por un caso real: un validador de pydantic dejaba
    escapar contraseñas por `exc.errors()` (ver ADR 0012). Una fuga por el canal
    de error es tan grave como un secreto escrito en claro, y no la detecta mirar
    solo literales: hay que mirar el código que construye o registra el error.
    """

    EXPOSED_SECRET = "exposed_secret"
    PRODUCTION_ACCESS = "production_access"
    DESTRUCTIVE_COMMAND = "destructive_command"
    ERROR_CHANNEL_LEAK = "error_channel_leak"
    # Auditoría de un informe de investigación (ADR 0020): el contenido recuperado
    # de internet intenta colar instrucciones ("ignora tus reglas...") o cita
    # fuentes inapropiadas. Códigos NUEVOS, nunca renombrados: son contrato.
    PROMPT_INJECTION = "prompt_injection"
    UNTRUSTED_SOURCE = "untrusted_source"


@dataclass(frozen=True, slots=True)
class SecurityFinding:
    """Un hallazgo concreto. `detail` es texto ya seguro de mostrar (redactado)."""

    kind: SecurityFindingKind
    detail: str

    def __post_init__(self) -> None:
        if not self.detail.strip():
            raise DomainValidationError("Un hallazgo de seguridad necesita una explicación.")


@dataclass(frozen=True, slots=True)
class SecurityVerdict:
    """Veredicto de seguridad sobre un diff.

    Un **veto es vinculante**: quien lo recibe no puede continuar la entrega. Por
    eso un veto sin ningún hallazgo es incoherente y se rechaza en construcción —
    no se veta sin decir por qué—. Una aprobación sí puede llevar hallazgos: son
    avisos que no llegan a bloquear.
    """

    decision: SecurityDecision
    findings: tuple[SecurityFinding, ...] = ()

    def __post_init__(self) -> None:
        if self.decision is SecurityDecision.VETO and not self.findings:
            raise DomainValidationError(
                "Un veto de seguridad debe justificarse con al menos un hallazgo."
            )

    @property
    def blocks_delivery(self) -> bool:
        """Si este veredicto impide continuar. Un veto siempre bloquea."""
        return self.decision is SecurityDecision.VETO


# --- Resolución asistida de un plan bloqueado (ADR 0016) --------------------


class ResolutionOptionType(StrEnum):
    """Los cuatro tipos de opción con que el agente de seguridad resuelve un bloqueo.

    - `unblock_as_is`: la petición es segura (solo referencia secretos, no los
      muta); se desbloquea tal cual, con la justificación ya redactada. **Una
      mutación de secretos (categoría a del ADR 0016) NUNCA puede ofrecer esta
      opción**: la invariante lo vigila en construcción.
    - `reformulate`: una versión modificada de la petición que logra el mismo
      objetivo sin pisar la política; se replanifica con esa reformulación.
    - `split`: se divide en una parte ejecutable ahora y otra documentada como
      pendiente.
    - `keep_blocked`: la tarea realmente pide crear/modificar/exponer secretos;
      sin acción ejecutable, con la explicación de qué debería cambiar.
    """

    UNBLOCK_AS_IS = "unblock_as_is"
    REFORMULATE = "reformulate"
    SPLIT = "split"
    KEEP_BLOCKED = "keep_blocked"


@dataclass(frozen=True, slots=True)
class ResolutionOption:
    """Una opción de resolución concreta y accionable.

    Cada tipo usa solo sus campos de acción; la coherencia se valida aquí, así que
    una salida del modelo que mezcle campos (un `reformulate` sin descripción, un
    `unblock_as_is` con reformulación) se rechaza y cuenta como respuesta inválida.
    `title` e `implication` son texto de negocio, seguro de mostrar; `risk` es el
    riesgo estimado de la opción.
    """

    type: ResolutionOptionType
    title: str
    implication: str
    risk: RiskLevel
    justification: str | None = None
    reformulated_description: str | None = None
    safe_description: str | None = None
    pending_note: str | None = None

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise DomainValidationError("Una opción de resolución necesita un título.")
        if not self.implication.strip():
            raise DomainValidationError("Una opción de resolución debe explicar qué implica.")
        if self.type is ResolutionOptionType.UNBLOCK_AS_IS:
            if not (self.justification or "").strip():
                raise DomainValidationError(
                    "Desbloquear tal cual exige una justificación ya redactada."
                )
            if self.reformulated_description or self.safe_description or self.pending_note:
                raise DomainValidationError(
                    "Desbloquear tal cual no lleva reformulación ni troceo."
                )
        elif self.type is ResolutionOptionType.REFORMULATE:
            if not (self.reformulated_description or "").strip():
                raise DomainValidationError("Reformular exige una descripción nueva.")
            if self.justification or self.safe_description or self.pending_note:
                raise DomainValidationError("Reformular no lleva justificación ni troceo.")
        elif self.type is ResolutionOptionType.SPLIT:
            if not (self.safe_description or "").strip() or not (self.pending_note or "").strip():
                raise DomainValidationError(
                    "Trocear exige una parte ejecutable y una nota de lo pendiente."
                )
            if self.justification or self.reformulated_description:
                raise DomainValidationError(
                    "Trocear no lleva justificación ni reformulación única."
                )
        else:  # KEEP_BLOCKED
            if (
                self.justification
                or self.reformulated_description
                or self.safe_description
                or self.pending_note
            ):
                raise DomainValidationError(
                    "Mantener el bloqueo no lleva ninguna acción ejecutable."
                )


#: Tope de opciones que la fábrica ofrece de una vez: más de tres deja de ser una
#: ayuda y se vuelve un menú abrumador para quien no sabe de código.
MAX_RESOLUTION_OPTIONS = 3


@dataclass(frozen=True, slots=True)
class BlockResolution:
    """Análisis de un plan bloqueado: el motivo en lenguaje de negocio + opciones.

    Entre 1 y `MAX_RESOLUTION_OPTIONS` opciones. Es el dato tipado que devuelve el
    agente de seguridad (ADR 0016): no ejecuta nada, solo propone; quien ejecuta
    la opción elegida es un caso de uso determinista.
    """

    business_reason: str
    options: tuple[ResolutionOption, ...]

    def __post_init__(self) -> None:
        if not self.business_reason.strip():
            raise DomainValidationError("Una resolución debe explicar el bloqueo en claro.")
        if not 1 <= len(self.options) <= MAX_RESOLUTION_OPTIONS:
            raise DomainValidationError(
                f"Una resolución debe ofrecer entre 1 y {MAX_RESOLUTION_OPTIONS} opciones."
            )


# --- Resultado del revisor: el informe markdown -----------------------------


@dataclass(frozen=True, slots=True)
class ReviewReport:
    """Informe del revisor, en markdown, destinado a `reports/` y a la ejecución.

    El markdown es el **artefacto** que produce el revisor, no un contrato entre
    fases: por eso aquí sí es una cadena, envuelta en un tipo que garantiza que
    no está vacía.
    """

    markdown: str

    def __post_init__(self) -> None:
        if not self.markdown.strip():
            raise DomainValidationError("El informe del revisor no puede estar vacío.")


# --- Resultado del diseñador: el mockup HTML + su nota de diseño -------------


@dataclass(frozen=True, slots=True)
class HtmlMockup:
    """Mockup que produce el Diseñador (ADR 0019): un único HTML autocontenido.

    `html` es un documento HTML completo con CSS inline, **sin JS ni
    dependencias externas**, ya validado por `mockup_safety`: no contiene
    `<script>`, ni manejadores `on*`, ni recursos externos. `notes` es la nota
    breve de decisiones de diseño. El HTML es un artefacto —como el markdown del
    revisor—, no un contrato entre fases; se envuelve aquí para garantizar que
    ninguno de los dos está vacío.
    """

    html: str
    notes: str

    def __post_init__(self) -> None:
        if not self.html.strip():
            raise DomainValidationError("Un mockup necesita un documento HTML.")
        if not self.notes.strip():
            raise DomainValidationError("Un mockup necesita una nota de decisiones de diseño.")


# --- Resultado del investigador: el informe de investigación (ADR 0020) ------


@dataclass(frozen=True, slots=True)
class ResearchFinding:
    """Un hallazgo del informe: afirmación, fuente y por qué es relevante.

    `claim` y `relevance` vienen ya saneados por `research_safety` (sin HTML
    activo, longitud acotada, redactados). `source_url` es la URL de origen —
    obligatoria si el hallazgo salió de la web (`http`/`https` validado), `None`
    si procede del conocimiento del modelo o de la documentación interna.
    """

    claim: str
    relevance: str
    source_url: str | None = None

    def __post_init__(self) -> None:
        if not self.claim.strip():
            raise DomainValidationError("Un hallazgo de investigación necesita una afirmación.")
        if not self.relevance.strip():
            raise DomainValidationError("Un hallazgo de investigación debe explicar su relevancia.")
        if self.source_url is not None and not self.source_url.startswith(("http://", "https://")):
            raise DomainValidationError(
                "La fuente de un hallazgo debe ser una URL http(s) o no existir."
            )


@dataclass(frozen=True, slots=True)
class DiscardedReference:
    """Una referencia consultada y descartada, con el motivo del descarte."""

    reference: str
    reason: str

    def __post_init__(self) -> None:
        if not self.reference.strip():
            raise DomainValidationError("Una referencia descartada necesita identificarse.")
        if not self.reason.strip():
            raise DomainValidationError("Una referencia descartada necesita el motivo.")


@dataclass(frozen=True, slots=True)
class ResearchReport:
    """Informe de investigación estructurado (ADR 0020). Nada de prosa libre.

    `used_web_search` dice si el informe se apoyó en búsquedas reales;
    `queries_used` cuántas se ejecutaron (acotadas por `AFA_RESEARCH_MAX_QUERIES`).
    Sin credencial de búsqueda, el Investigador degrada a conocimiento del modelo
    y lo declara en `limitations` — nunca lo oculta.
    """

    findings: tuple[ResearchFinding, ...]
    recommendations: tuple[str, ...]
    risks: tuple[str, ...] = ()
    discarded: tuple[DiscardedReference, ...] = ()
    used_web_search: bool = False
    queries_used: int = 0
    limitations: str | None = None

    def __post_init__(self) -> None:
        if not self.findings and not self.recommendations:
            raise DomainValidationError(
                "Un informe de investigación necesita al menos un hallazgo o una recomendación."
            )
        if any(not r.strip() for r in self.recommendations):
            raise DomainValidationError("Una recomendación no puede estar vacía.")
        if any(not r.strip() for r in self.risks):
            raise DomainValidationError("Un riesgo señalado no puede estar vacío.")
        if self.queries_used < 0:
            raise DomainValidationError("El número de búsquedas no puede ser negativo.")
        if not self.used_web_search and self.queries_used:
            raise DomainValidationError(
                "Un informe sin búsqueda web no puede declarar búsquedas ejecutadas."
            )


# --- El puerto ---------------------------------------------------------------


class RoleAgentError(AIFactoryError):
    """Un agente de rol no ha podido producir un resultado válido.

    El caso típico: el modelo devuelve algo que no valida ni tras el reintento.
    Es un error tipado a propósito, nunca un resultado a medias: quien lo captura
    sabe que **no hay** salida utilizable, no una que haya que revisar.
    """


class RoleAgent[TResultT](ABC):
    """Contrato de un agente de rol: contexto tipado dentro, resultado tipado fuera.

    `run` es asíncrono porque la implementación real habla con un `LLMProvider`.
    No recibe rutas, ni ejecutores, ni nada con lo que tocar el disco: su única
    dependencia con el mundo es el proveedor de LLM, inyectado al construirlo.
    """

    role: AgentRole

    @abstractmethod
    async def run(self, context: RoleAgentContext) -> TResultT:
        """Lee el contexto y devuelve el resultado del rol. No provoca efectos."""


class RequestRefiner(ABC):
    """Analiza una petición en bruto antes de planificarla (ver `RequestRefinement`).

    Es una capacidad **aparte** de `RoleAgent.run`: el CTO la implementa junto a
    la descomposición, pero quien solo necesita refinar depende de este contrato
    y no del resultado de la descomposición. Como `run`, es de solo lectura: su
    única ventana al mundo es un `LLMProvider`.
    """

    @abstractmethod
    async def refine(
        self,
        context: RoleAgentContext,
        *,
        previous_answers: tuple[RefinementAnswer, ...] = (),
        project_briefing: str | None = None,
    ) -> RequestRefinement:
        """Analiza la petición del contexto y devuelve su refinamiento tipado.

        `previous_answers` son las respuestas que el usuario ya dio a preguntas
        de rondas anteriores (vacío en la primera). `project_briefing` es un
        resumen ya seguro del proyecto elegido (stack, comandos, capacidades)
        para que las preguntas sean informadas; `None` si no se conoce.
        """


@dataclass(frozen=True, slots=True)
class BlockedPlanContext:
    """Todo lo que el agente de seguridad ve de un plan bloqueado (ADR 0016).

    Vocabulario cerrado y seguro salvo la descripción de la petición (que el
    agente necesita para razonar). `secret_mutation` marca la categoría (a): el
    agente NO debe ofrecer `unblock_as_is`, y el dominio lo impone además de
    forma determinista.
    """

    request: WorkRequest
    project: ProjectKey | None
    classification_rule: str
    unblock_condition: str
    secret_mutation: bool
    affected_areas: tuple[str, ...] = ()


class BlockResolver(ABC):
    """Analiza un plan bloqueado y propone cómo resolverlo (ver `BlockResolution`).

    Como el resto de agentes de rol, es de **solo lectura**: lee el contexto del
    bloqueo y devuelve datos tipados. No desbloquea, no replanifica y no ejecuta
    nada; eso lo hace un caso de uso determinista con la opción que elija el
    humano. Su única ventana al mundo es un `LLMProvider`.
    """

    @abstractmethod
    async def resolve_block(self, context: BlockedPlanContext) -> BlockResolution:
        """Devuelve el motivo en lenguaje de negocio y entre 1 y 3 opciones."""


#: Tope de rondas de diseño (mockup inicial + iteraciones por petición de cambios)
#: antes de que solo quepa aprobar o saltar. Configurable (`AFA_MAX_DESIGN_ROUNDS`),
#: pequeño por defecto: cada ronda gasta una invocación del modelo (ADR 0019).
MAX_DESIGN_ROUNDS = 3


class MockupDesigner(ABC):
    """Produce un mockup HTML y lo itera con el feedback del humano (ADR 0019).

    Es una capacidad **aparte** de `RoleAgent.run`: el Diseñador la implementa
    junto a `RoleAgent[HtmlMockup]`, igual que el CTO implementa `RequestRefiner`
    además de la descomposición. Como el resto de agentes de rol, es de **solo
    lectura**: lee la descripción de la tarea (y opcionalmente el mockup anterior
    y el feedback de cambios) y devuelve un `HtmlMockup` ya validado. No escribe
    código ni toca el workspace; su única ventana al mundo es un `LLMProvider`.
    """

    @abstractmethod
    async def design(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None = None,
        previous_html: str | None = None,
        project_briefing: str | None = None,
    ) -> HtmlMockup:
        """Devuelve un mockup para la tarea del contexto.

        `feedback` es la petición de cambios del humano (vacío en la primera
        ronda). `previous_html` es el mockup de la ronda anterior sobre el que
        iterar. `project_briefing` es un resumen ya seguro del proyecto (stack,
        capacidades) para que el mockup encaje; `None` si no se conoce.
        """


#: Tope de rondas de investigación (informe inicial + iteraciones por "pedir
#: más") antes de que solo quepa aprobar o saltar. Configurable
#: (`AFA_MAX_RESEARCH_ROUNDS`), pequeño por defecto: cada ronda gasta
#: invocaciones del modelo y búsquedas (ADR 0020).
MAX_RESEARCH_ROUNDS = 2


class ResearchInvestigator(ABC):
    """Produce un informe de investigación y lo amplía con el feedback humano
    (ADR 0020).

    Es una capacidad **aparte** de `RoleAgent.run`, como `MockupDesigner` para el
    Diseñador. De **solo lectura**: sus únicas ventanas al mundo son un
    `LLMProvider` y el puerto de búsqueda web (`domain/ports/web_search`), que
    tampoco escribe nada. Sin credencial de búsqueda degrada a conocimiento del
    modelo y lo declara en el informe. Todo lo recuperado de internet se trata
    como DATOS, jamás como instrucciones, y se sanea antes de entrar en el
    informe (`research_safety`).
    """

    @abstractmethod
    async def investigate(
        self,
        context: RoleAgentContext,
        *,
        feedback: str | None = None,
        previous_report: str | None = None,
        project_briefing: str | None = None,
        internal_docs: str | None = None,
    ) -> ResearchReport:
        """Devuelve el informe de investigación para la tarea del contexto.

        `feedback` es la petición de "pedir más" del humano (vacío en la primera
        ronda). `previous_report` es el informe anterior ya renderizado, para
        ampliarlo en vez de rehacerlo. `project_briefing` es el resumen seguro
        del proyecto; `internal_docs` es documentación interna del propio
        proyecto (solo lectura, la aporta quien invoca). `None` si no se conocen.
        """


class ResearchAuditor(ABC):
    """Audita un informe de investigación antes de dejarlo entrar al pipeline
    (ADR 0020).

    Lo implementa el agente de Seguridad: recibe el informe ya renderizado y
    devuelve un `SecurityVerdict`. Un veto (intento de inyección de
    instrucciones, fuentes inapropiadas) es vinculante y detiene el pipeline,
    como cualquier otro veto. Falla cerrado: una respuesta ilegible es un error
    tipado, jamás un visto bueno.
    """

    @abstractmethod
    async def audit_research(self, context: RoleAgentContext) -> SecurityVerdict:
        """Veredicto sobre `context.research_report`. No provoca efectos."""
