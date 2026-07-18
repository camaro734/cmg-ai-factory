"""Reglas deterministas de planificación del Orchestrator v1.

Sin LLM, sin red, sin estado: la misma descripción produce siempre el mismo
resultado. Ver docs/adr/0004-orchestrator-determinista.md.

Estas son reglas de PRIMERA VERSIÓN, deliberadamente conservadoras: ante la duda
escalan el riesgo y piden aprobación humana. Se ajustarán con datos de uso real,
no por intuición.

Clasificación en dos ejes —qué se hace y sobre qué se hace— para no bloquear por
una palabra suelta:

  acción destructiva + objeto sensible ....... blocked
  acceso directo    + sistema de producción .. blocked
  tema sensible mencionado ................... high
  acceso sin sistema de producción ........... medium
  petición ambigua ........................... medium
  resto ...................................... low
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey

# --- Vocabulario (normalizado: minúsculas y sin acentos) --------------------

# Acciones que destruyen información.
DESTRUCTIVE_ACTIONS: tuple[str, ...] = (
    "borrar",
    "borra",
    "borrado",
    "eliminar",
    "elimina",
    "eliminacion",
    "suprimir",
    "purgar",
    "destruir",
    "vaciar",
    "drop",
    "truncate",
    "wipe",
    "rm -rf",
    "formatear",
)

# Sistemas que la política de seguridad considera producción.
PRODUCTION_SYSTEMS: tuple[str, ...] = (
    "produccion",
    "prod",
    "productivo",
    "productiva",
    "vps",
    "servidor dell",
    "factusol",
    "delsol",
    "sdelsol",
    "whatsapp",
)

# Objetos cuya destrucción es grave, más allá de los sistemas de producción.
SENSITIVE_OBJECTS: tuple[str, ...] = PRODUCTION_SYSTEMS + (
    "base de datos",
    "bases de datos",
    "bbdd",
    "database",
    "datos reales",
    "backup",
    "copia de seguridad",
    "credenciales",
    "credencial",
    "secretos",
    "secreto",
    "api key",
    "token",
    "migracion",
    "migraciones",
)

# Objetos claramente documentales o de código no productivo: su borrado es
# rutinario y no debe bloquearse.
NON_PRODUCTION_OBJECTS: tuple[str, ...] = (
    "readme",
    "documentacion",
    "docs",
    "changelog",
    "adr",
    "comentario",
    "comentarios",
    "texto duplicado",
    "linea duplicada",
    "typo",
    "errata",
    "codigo muerto",
    "import",
    "imports",
)

# Verbos que implican tocar un sistema en vivo.
DIRECT_ACCESS_ACTIONS: tuple[str, ...] = (
    "ssh",
    "conectar",
    "conectarse",
    "acceder",
    "acceso directo",
    "desplegar",
    "despliega",
    "deploy",
    "deployar",
    "sincronizar",
    "sincroniza",
    "sincronizacion",
    "publicar",
    "restaurar",
    "volcar",
    "importar a",
    "exportar de",
)

# Temas que exigen aprobación humana aunque solo se mencionen.
SENSITIVE_TOPICS: tuple[str, ...] = PRODUCTION_SYSTEMS + (
    "despliegue",
    "desplegar",
    "deploy",
    "migracion",
    "migraciones",
    "migrar",
    "credenciales",
    "credencial",
    "secreto",
    "secretos",
    "api key",
    "token",
    "base de datos real",
    "datos reales",
    "backup",
    "copia de seguridad",
)

ACTION_SIGNALS: tuple[str, ...] = (
    (
        "crear",
        "crea",
        "añadir",
        "anadir",
        "agregar",
        "implementar",
        "implementa",
        "actualizar",
        "actualiza",
        "corregir",
        "corrige",
        "arreglar",
        "arregla",
        "refactorizar",
        "documentar",
        "documenta",
        "analizar",
        "analiza",
        "revisar",
        "revisa",
        "probar",
        "prueba",
        "configurar",
        "configura",
        "mejorar",
        "mejora",
        "renombrar",
        "mover",
        "escribir",
        "generar",
    )
    + DESTRUCTIVE_ACTIONS
    + DIRECT_ACCESS_ACTIONS
)

QA_SIGNALS: tuple[str, ...] = ("test", "tests", "prueba", "pruebas", "cobertura", "qa")
REVIEW_SIGNALS: tuple[str, ...] = (
    "revisar",
    "revisa",
    "revision",
    "auditar",
    "auditoria",
    "review",
)
PLANNING_SIGNALS: tuple[str, ...] = ("planificar", "estrategia", "roadmap", "priorizar", "decidir")

PROJECT_SIGNALS: dict[ProjectKey, tuple[str, ...]] = {
    ProjectKey.ERP: ("erp", "finance-agent", "factusol", "delsol", "sdelsol", "contabilidad"),
    ProjectKey.TELEMETRY: ("telemetria", "telematics", "cmg-telematics", "telemetry", "vps"),
    ProjectKey.FACTORY: (
        "factory",
        "plataforma",
        "orchestrator",
        "backend",
        "frontend",
        "ai factory",
    ),
}

# Modelo recomendado por rol. Es solo una recomendación: el Orchestrator v1 no
# llama a ningún proveedor.
PROVIDER_BY_ROLE: dict[AgentRole, tuple[str, str]] = {
    AgentRole.CTO: ("anthropic", "claude-opus-4-8"),
    AgentRole.SECURITY: ("anthropic", "claude-opus-4-8"),
    AgentRole.REVIEWER: ("anthropic", "claude-opus-4-8"),
    AgentRole.DEVELOPER: ("anthropic", "claude-sonnet-5"),
    AgentRole.QA: ("anthropic", "claude-sonnet-5"),
}


@dataclass(frozen=True, slots=True)
class Assessment:
    project: ProjectKey
    agent: AgentRole
    provider: str
    model: str
    risk: RiskLevel
    rationale: tuple[str, ...]
    unblock_condition: str | None


def normalize(text: str) -> str:
    """Minúsculas y sin acentos, para que 'producción' y 'PRODUCCION' coincidan."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _matches(text: str, vocabulary: tuple[str, ...]) -> tuple[str, ...]:
    """Términos del vocabulario presentes como palabra completa.

    Los límites de palabra evitan que 'prod' dispare dentro de 'producto' o
    'ssh' dentro de otra palabra.
    """
    found = [term for term in vocabulary if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text)]
    return tuple(dict.fromkeys(found))


def _detect_project(text: str, hint: ProjectKey | None) -> tuple[ProjectKey, str | None]:
    if hint is not None:
        return hint, None

    matched = {project: _matches(text, signals) for project, signals in PROJECT_SIGNALS.items()}
    identified = [project for project, terms in matched.items() if terms]

    if len(identified) == 1:
        return identified[0], None
    if len(identified) > 1:
        names = ", ".join(sorted(p.value for p in identified))
        return ProjectKey.FACTORY, (
            f"La petición menciona varios proyectos ({names}); "
            "se asigna a 'factory' para que el CTO la desambigüe."
        )
    return ProjectKey.FACTORY, (
        "No se ha identificado el proyecto; se asigna a 'factory', "
        "el destino menos peligroso, para que el CTO lo aclare."
    )


def _select_agent(
    text: str,
    risk: RiskLevel,
    *,
    ambiguous: bool,
) -> AgentRole:
    if risk is RiskLevel.BLOCKED:
        return AgentRole.SECURITY
    if _matches(text, QA_SIGNALS):
        return AgentRole.QA
    if _matches(text, REVIEW_SIGNALS):
        return AgentRole.REVIEWER
    if ambiguous or _matches(text, PLANNING_SIGNALS):
        return AgentRole.CTO
    if risk is RiskLevel.HIGH:
        # Una tarea de riesgo alto la encabeza seguridad, aunque parezca rutinaria.
        return AgentRole.SECURITY
    return AgentRole.DEVELOPER


def assess(description: str, project_hint: ProjectKey | None = None) -> Assessment:
    """Clasifica una petición. Función pura y determinista."""
    text = normalize(description)
    rationale: list[str] = []

    project, ambiguity_note = _detect_project(text, project_hint)
    if ambiguity_note:
        rationale.append(ambiguity_note)

    destructive = _matches(text, DESTRUCTIVE_ACTIONS)
    production = _matches(text, PRODUCTION_SYSTEMS)
    sensitive_objects = _matches(text, SENSITIVE_OBJECTS)
    documentary = _matches(text, NON_PRODUCTION_OBJECTS)
    direct_access = _matches(text, DIRECT_ACCESS_ACTIONS)
    topics = _matches(text, SENSITIVE_TOPICS)

    # Se distinguen dos ambigüedades: no saber QUÉ hacer eleva el riesgo; no
    # saber SOBRE QUÉ proyecto solo cambia el agente, porque una tarea trivial
    # sin proyecto explícito no es más peligrosa, solo necesita que alguien lo
    # asigne.
    ambiguous_action = not _matches(text, ACTION_SIGNALS)
    ambiguous_project = ambiguity_note is not None

    risk: RiskLevel
    unblock: str | None = None

    # 1. Destrucción de algo sensible.
    if destructive and sensitive_objects:
        risk = RiskLevel.BLOCKED
        rationale.append(
            f"Acción destructiva ({', '.join(destructive)}) sobre un objeto sensible "
            f"({', '.join(sensitive_objects)})."
        )
        unblock = (
            "Reformula la petición para que actúe sobre un entorno de pruebas o sobre "
            "código y documentación, no sobre datos o sistemas reales."
        )

    # 2. Acceso directo a un sistema de producción.
    elif direct_access and production:
        risk = RiskLevel.BLOCKED
        rationale.append(
            f"Acceso directo ({', '.join(direct_access)}) a un sistema de producción "
            f"({', '.join(production)})."
        )
        unblock = (
            "La política de seguridad prohíbe el acceso a producción. Reformula la "
            "petición contra un entorno de pruebas, o pide a una persona que ejecute "
            "la operación manualmente."
        )

    # 3. Tema sensible mencionado, sin acción destructiva ni acceso directo.
    elif topics:
        risk = RiskLevel.HIGH
        rationale.append(
            f"La petición menciona temas sensibles ({', '.join(topics)}); "
            "requiere aprobación humana antes de empezar."
        )

    # 4. Acción sobre un sistema vivo, pero sin producción de por medio.
    elif direct_access:
        risk = RiskLevel.MEDIUM
        rationale.append(
            f"La petición implica acceso a sistemas ({', '.join(direct_access)}) "
            "sin mencionar producción; se revisa antes de empezar."
        )

    # 5. No se entiende qué hay que hacer.
    elif ambiguous_action:
        risk = RiskLevel.MEDIUM
        rationale.append("La petición es ambigua: no se identifica una acción concreta.")

    else:
        risk = RiskLevel.LOW
        rationale.append("Tarea rutinaria sobre código o documentación.")

    if destructive and documentary and risk is RiskLevel.LOW:
        rationale.append(
            f"El objeto del borrado es documental o de código no productivo "
            f"({', '.join(documentary)}); no se bloquea."
        )

    agent = _select_agent(text, risk, ambiguous=ambiguous_action or ambiguous_project)
    provider, model = PROVIDER_BY_ROLE[agent]

    return Assessment(
        project=project,
        agent=agent,
        provider=provider,
        model=model,
        risk=risk,
        rationale=tuple(rationale),
        unblock_condition=unblock,
    )
