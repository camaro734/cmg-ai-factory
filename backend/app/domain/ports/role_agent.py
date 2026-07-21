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
