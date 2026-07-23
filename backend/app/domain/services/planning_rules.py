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

Un riesgo `blocked` no propone pasos y no existe ninguna política que lo
convierta en ejecutable: es el techo de riesgo, sin excepción (ver ADR 0004).

Negación: "no eliminar producción", "sin acceder a producción" o "queda fuera
del alcance sincronizar Factusol" mencionan un verbo peligroso sin solicitarlo.
El clasificador ignora esos verbos al decidir bloqueo/acceso directo (reglas 1
y 2), pero NO deja de considerar sensible el objeto o sistema mencionado: la
mención de un tema sensible (regla 3, aprobación reforzada) no cambia por
negación, solo la interpretación de la acción sobre él.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.domain.entities.agent import AgentRole
from app.domain.entities.execution_plan import BlockCategory, RiskLevel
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

# Seguridad y permisos: la tarea puede no tocar producción y aun así ser
# sensible por sí misma (ADR de aprobación de riesgo alto/crítico).
SECURITY_TOPICS: tuple[str, ...] = (
    "seguridad",
    "vulnerabilidad",
    "vulnerabilidades",
    "exploit",
    "autenticacion",
    "autorizacion",
    "cifrado",
    "encriptacion",
)

PERMISSIONS_TOPICS: tuple[str, ...] = (
    "permisos",
    "permiso",
    "roles",
    "privilegios",
    "control de acceso",
    "rol de administrador",
    "iam",
)

INFRASTRUCTURE_TOPICS: tuple[str, ...] = (
    "infraestructura",
    "firewall",
    "kubernetes",
    "servidores",
)

# Temas que exigen aprobación humana aunque solo se mencionen.
SENSITIVE_TOPICS: tuple[str, ...] = (
    PRODUCTION_SYSTEMS
    + SECURITY_TOPICS
    + PERMISSIONS_TOPICS
    + INFRASTRUCTURE_TOPICS
    + (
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
        "contraseña",
        "contrasena",
        "password",
        "clave de api",
        "clave secreta",
        "cofre",
        "base de datos real",
        "datos reales",
        "backup",
        "copia de seguridad",
    )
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

# Señales de tarea VISUAL (interfaz/apariencia, ADR 0019): un cambio de cómo se
# ve algo, no solo de qué hace. Detectan que conviene generar un mockup aprobable
# antes del developer. Se comprueban siempre (negadas o no): igual que un tema
# sensible, mencionar la interfaz basta para ofrecer la fase de diseño. Es una
# heurística; el usuario puede forzarla con el toggle "Tarea visual".
VISUAL_SIGNALS: tuple[str, ...] = (
    "ui",
    "interfaz",
    "pantalla",
    "vista",
    "pagina",
    "maquetar",
    "maqueta",
    "mockup",
    "diseno",
    "rediseno",
    "estilo",
    "estilos",
    "css",
    "layout",
    "componente",
    "boton",
    "botones",
    "formulario",
    "landing",
    "color",
    "colores",
    "tipografia",
    "responsive",
    "apariencia",
    "aspecto",
    "visual",
    "frontend",
)

# Señales de tarea que MERECE INVESTIGACIÓN PREVIA (ADR 0020): la petición pide
# comparar, evaluar o elegir entre alternativas, o depende de conocimiento
# externo (una librería, un estándar, "mejores prácticas"). Detectan que conviene
# ofrecer la fase de investigación antes del diseño y del developer. Es una
# heurística; el usuario puede forzarla con el toggle "Investigar antes", y el
# CTO puede sugerirla por tarea al descomponer (informativa, como `visual`).
RESEARCH_SIGNALS: tuple[str, ...] = (
    "investiga",
    "investigar",
    "investigacion",
    "compara",
    "comparar",
    "comparativa",
    "evalua",
    "evaluar",
    "alternativas",
    "que libreria",
    "que librerias",
    "libreria adecuada",
    "mejores practicas",
    "buenas practicas",
    "estado del arte",
    "benchmark",
    "documentate",
    "estudia",
)

# Negación simple, en español e inglés: marcan que el verbo que sigue no se
# está solicitando, sino descartando o describiendo como una restricción.
NEGATION_MARKERS: tuple[str, ...] = (
    "no",
    "nunca",
    "jamas",
    "tampoco",
    "sin",
    "not",
    "never",
    "without",
    "don't",
    "doesn't",
    "dont",
    "doesnt",
)

# Frases que declaran una acción fuera del alcance de la tarea, en cualquier
# posición de la frase (a diferencia de NEGATION_MARKERS, que deben preceder
# al verbo).
OUT_OF_SCOPE_PHRASES: tuple[str, ...] = (
    "fuera de alcance",
    "fuera del alcance",
    "no forma parte del alcance",
    "out of scope",
)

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
    # El planner determinista nunca selecciona al Diseñador (su fase la decide
    # `visual`, ADR 0019), pero todo rol declara proveedor y modelo por invariante.
    AgentRole.DESIGNER: ("anthropic", "claude-sonnet-4-6"),
    # Tampoco selecciona al Investigador (su fase la decide `research`, ADR 0020).
    AgentRole.RESEARCHER: ("anthropic", "claude-sonnet-4-6"),
}


#: Medidas de seguridad exigidas a cualquier plan que no sea de riesgo bajo.
#: Repiten las invariantes globales de AGENTS.md a propósito: quien aprueba una
#: tarea de riesgo alto o crítico debe verlas explícitas, no dar por hecho que
#: se cumplen.
BASE_REQUIRED_SECURITY_MEASURES: tuple[str, ...] = (
    "Ejecutar siempre en una rama y un workspace aislados; nunca directamente sobre main.",
    "Ejecutar las verificaciones automáticas del proyecto antes de abrir el Pull Request.",
    "Abrir un Pull Request; la fusión final nunca es automática y exige revisión humana.",
)

CREDENTIALS_TERMS: tuple[str, ...] = (
    "credenciales",
    "credencial",
    "secreto",
    "secretos",
    "api key",
    "token",
    "contraseña",
    "contrasena",
    "password",
    "clave de api",
    "clave secreta",
)

# Verbos que **mutan** un secreto: lo crean, lo cambian, lo revelan o lo borran.
# Aplicados sobre una credencial/secreto son la categoría (a) del ADR 0016:
# bloqueo sin excepción. NO incluyen verbos ambiguos como "configurar" (que tanto
# vale para crear un secreto como para leerlo), ni verbos de solo lectura
# ("obtener", "leer", "usar", "consumir"): esos son referencia, no mutación.
SECRET_CREATE_ACTIONS: tuple[str, ...] = (
    "crear",
    "crea",
    "generar",
    "genera",
    "anadir",
    "agregar",
    "guardar",
    "almacenar",
    "escribir",
)
SECRET_MODIFY_ACTIONS: tuple[str, ...] = (
    "modificar",
    "modifica",
    "cambiar",
    "cambia",
    "actualizar",
    "actualiza",
    "rotar",
    "rota",
    "editar",
    "edita",
    "reemplazar",
    "reemplaza",
    "sustituir",
    "sustituye",
)
SECRET_EXPOSE_ACTIONS: tuple[str, ...] = (
    "exponer",
    "expon",
    "expone",
    "mostrar",
    "muestra",
    "imprimir",
    "imprime",
    "loggear",
    "logear",
    "filtrar",
    "filtra",
    "hardcodear",
    "hardcodea",
    "revelar",
    "revela",
    "volcar",
    "publicar",
    "publica",
)
SECRET_MUTATION_ACTIONS: tuple[str, ...] = (
    SECRET_CREATE_ACTIONS + SECRET_MODIFY_ACTIONS + SECRET_EXPOSE_ACTIONS + DESTRUCTIVE_ACTIONS
)

#: Palabras que pueden mediar entre el verbo de mutación y el secreto sin que
#: dejen de estar "cerca": artículos, preposiciones y demostrativos. Permiten
#: que "crea una nueva credencial" o "rota las claves de API" cuenten, mientras
#: que "crea un endpoint que lee las credenciales del cofre" (verbo lejos del
#: objeto, mediado por una oración) no.
_SECRET_PROXIMITY_WINDOW = 4

DATA_TERMS: tuple[str, ...] = (
    "base de datos",
    "bases de datos",
    "bbdd",
    "database",
    "backup",
    "copia de seguridad",
    "datos reales",
    "base de datos real",
    "migracion",
    "migraciones",
)


# Nombre en lenguaje claro de la regla que clasifica un plan. Todo plan expone el
# suyo (ADR 0016, punto 3). Vocabulario cerrado: seguro de mostrar y de auditar.
RULE_SECRET_MUTATION = "Secretos: la tarea crea, modifica, expone o borra credenciales."
RULE_DESTRUCTIVE_SENSITIVE = "Destrucción de datos o de un sistema sensible."
RULE_PRODUCTION_ACCESS = "Acceso directo a un sistema de producción."
RULE_SENSITIVE_TOPIC = "Tema sensible: exige aprobación humana antes de empezar."
RULE_SYSTEM_ACCESS = "Acceso a sistemas en vivo, sin producción de por medio."
RULE_AMBIGUOUS = "Petición ambigua: no se identifica una acción concreta."
RULE_ROUTINE = "Tarea rutinaria sobre código o documentación."
RULE_ADMIN_UNBLOCK = "Desbloqueo autorizado por un administrador (caso frontera)."


@dataclass(frozen=True, slots=True)
class Assessment:
    project: ProjectKey
    agent: AgentRole
    provider: str
    model: str
    risk: RiskLevel
    rationale: tuple[str, ...]
    unblock_condition: str | None
    # Regla que clasificó, en lenguaje claro, y —si se bloqueó— por qué categoría.
    classification_rule: str = ""
    block_category: BlockCategory | None = None
    # Vocabulario cerrado, nunca texto libre de la petición: seguro de mostrar
    # en una ventana de confirmación y de guardar en auditoría.
    affected_areas: tuple[str, ...] = ()
    required_security_measures: tuple[str, ...] = ()
    # La tarea es visual (interfaz/apariencia): el pipeline ofrecerá la fase de
    # diseño aprobable antes del developer (ADR 0019). Heurística, informativa.
    visual: bool = False
    # La tarea lleva investigación previa (ADR 0020): el pipeline ofrecerá la
    # fase de investigación aprobable al principio. Heurística, informativa.
    research: bool = False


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


_CLAUSE_BOUNDARY = re.compile(r"[.,;:\n]")

#: Cuántas palabras antes del verbo se examinan en busca de un negador. Cubre
#: "no vamos a exponer" o "nunca se debe sincronizar" sin cruzar a la cláusula
#: anterior.
_NEGATION_WINDOW = 4


def _clause_bounds(text: str, index: int) -> tuple[int, int]:
    """Límites de la cláusula (separada por puntuación) que contiene `index`."""
    start = 0
    for boundary in _CLAUSE_BOUNDARY.finditer(text, 0, index):
        start = boundary.end()
    end_match = _CLAUSE_BOUNDARY.search(text, index)
    end = end_match.start() if end_match else len(text)
    return start, end


def _is_negated(text: str, match_start: int) -> bool:
    """Si la aparición de un término en `match_start` está en contexto negado.

    Dos formas de negación: un negador ("no", "sin", "never"...) entre las
    pocas palabras previas al término, o una frase de fuera de alcance en
    cualquier parte de la misma cláusula.
    """
    clause_start, clause_end = _clause_bounds(text, match_start)
    clause = text[clause_start:clause_end]
    if any(phrase in clause for phrase in OUT_OF_SCOPE_PHRASES):
        return True

    preceding_words = text[clause_start:match_start].split()
    return any(word in NEGATION_MARKERS for word in preceding_words[-_NEGATION_WINDOW:])


def _matches_affirmative(text: str, vocabulary: tuple[str, ...]) -> tuple[str, ...]:
    """Como `_matches`, pero descarta menciones en contexto negado.

    Evita que "no eliminar producción" o "queda fuera del alcance sincronizar"
    se interpreten como una acción realmente solicitada. Solo se usa sobre
    vocabulario de ACCIÓN (verbos); los sustantivos (sistemas, objetos, temas)
    se siguen detectando con `_matches` sin importar la negación, porque
    mencionar un tema sensible sigue exigiendo aprobación humana (regla 3).
    """
    found: list[str] = []
    for term in vocabulary:
        pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
        for occurrence in re.finditer(pattern, text):
            if not _is_negated(text, occurrence.start()):
                found.append(term)
                break
    return tuple(dict.fromkeys(found))


def _acts_within(
    text: str,
    verbs: tuple[str, ...],
    objects: tuple[str, ...],
    window: int,
) -> tuple[str, str] | None:
    """Primer par (verbo, objeto) donde un verbo **afirmativo** cae a `window`
    palabras o menos de un objeto. `None` si ninguno.

    Mide la cercanía en palabras entre el verbo y el objeto (en cualquier orden),
    no la mera coaparición en el texto: así "rota las credenciales" (mutación,
    el verbo actúa sobre el secreto) se distingue de "crea un endpoint que lee
    las credenciales del cofre" (referencia, el verbo actúa sobre otra cosa). El
    verbo negado no cuenta: "no expongas las credenciales" no dispara.
    """
    verb_spans = [
        (term, match.start(), match.end())
        for term in verbs
        for match in re.finditer(rf"(?<!\w){re.escape(term)}(?!\w)", text)
        if not _is_negated(text, match.start())
    ]
    if not verb_spans:
        return None
    object_spans = [
        (term, match.start(), match.end())
        for term in objects
        for match in re.finditer(rf"(?<!\w){re.escape(term)}(?!\w)", text)
    ]
    for verb, verb_start, verb_end in verb_spans:
        for obj, obj_start, obj_end in object_spans:
            if verb_end <= obj_start:
                gap = len(text[verb_end:obj_start].split())
            elif obj_end <= verb_start:
                gap = len(text[obj_end:verb_start].split())
            else:
                gap = 0
            if gap <= window:
                return (verb, obj)
    return None


def _negated_only(text: str, vocabulary: tuple[str, ...]) -> tuple[str, ...]:
    """Términos del vocabulario presentes solo en contexto negado.

    Se usa para explicar en el `rationale` por qué una mención de un verbo
    peligroso no elevó el riesgo: la persona que revisa el plan debe ver que
    se detectó y se descartó a propósito, no que pasó desapercibida.
    """
    affirmative = set(_matches_affirmative(text, vocabulary))
    return tuple(term for term in _matches(text, vocabulary) if term not in affirmative)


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


def assess(
    description: str,
    project_hint: ProjectKey | None = None,
    *,
    unblocked: bool = False,
    visual_override: bool | None = None,
    research_override: bool | None = None,
) -> Assessment:
    """Clasifica una petición. Función pura y determinista.

    `unblocked` solo lo pone el desbloqueo por administrador (ADR 0016): un
    bloqueo de categoría **frontera** pasa a riesgo alto, ejecutable con las
    medidas reforzadas; un bloqueo de categoría **mutación de secretos** NO se
    desbloquea jamás, tenga o no `unblocked=True`. Nadie fuera del caso de uso de
    desbloqueo (con permiso de administrador, justificación y auditoría) debe
    pasar `unblocked=True`.

    `visual_override` es la preferencia del usuario (ADR 0019): `None` deja
    decidir a la heurística (`VISUAL_SIGNALS`); `True`/`False` la fuerza. El
    resultado es siempre determinista dados los mismos argumentos.

    `research_override` es la preferencia del toggle "Investigar antes"
    (ADR 0020), con el mismo contrato que `visual_override` sobre la heurística
    de `RESEARCH_SIGNALS`.
    """
    text = normalize(description)
    rationale: list[str] = []

    project, ambiguity_note = _detect_project(text, project_hint)
    if ambiguity_note:
        rationale.append(ambiguity_note)

    # Vocabulario de ACCIÓN (verbos): solo cuenta si se solicita de verdad, no
    # si aparece negado ("no eliminar", "sin sincronizar", "never deploy") o
    # marcado como fuera de alcance.
    destructive = _matches_affirmative(text, DESTRUCTIVE_ACTIONS)
    direct_access = _matches_affirmative(text, DIRECT_ACCESS_ACTIONS)

    # Vocabulario de OBJETO/TEMA (sustantivos): se detecta siempre, negado o
    # no, porque mencionar un sistema de producción o un tema sensible sigue
    # exigiendo aprobación humana (regla 3, aprobación reforzada) aunque la
    # petición diga explícitamente que no se va a tocar.
    production = _matches(text, PRODUCTION_SYSTEMS)
    sensitive_objects = _matches(text, SENSITIVE_OBJECTS)
    documentary = _matches(text, NON_PRODUCTION_OBJECTS)
    topics = _matches(text, SENSITIVE_TOPICS)

    negated_actions = tuple(
        dict.fromkeys(
            _negated_only(text, DESTRUCTIVE_ACTIONS) + _negated_only(text, DIRECT_ACCESS_ACTIONS)
        )
    )
    if negated_actions:
        rationale.append(
            f"Se detecta una negación explícita sobre ({', '.join(negated_actions)}); "
            "no se interpreta como una acción solicitada, sino como una restricción, "
            "medida de protección o exclusión de alcance."
        )

    # Se distinguen dos ambigüedades: no saber QUÉ hacer eleva el riesgo; no
    # saber SOBRE QUÉ proyecto solo cambia el agente, porque una tarea trivial
    # sin proyecto explícito no es más peligrosa, solo necesita que alguien lo
    # asigne.
    ambiguous_action = not _matches_affirmative(text, ACTION_SIGNALS)
    ambiguous_project = ambiguity_note is not None

    # Mutación de un secreto: un verbo de crear/modificar/exponer/borrar cerca de
    # una credencial. Es la categoría (a) del ADR 0016. Solo referenciar un
    # secreto (sin mutarlo) NO cae aquí: se queda en "tema sensible" (regla 3).
    secret_mutation = _acts_within(
        text, SECRET_MUTATION_ACTIONS, CREDENTIALS_TERMS, _SECRET_PROXIMITY_WINDOW
    )

    risk: RiskLevel
    unblock: str | None = None
    classification_rule: str
    block_category: BlockCategory | None = None

    # 0. Crear/modificar/exponer/borrar un secreto: bloqueo sin excepción (a).
    if secret_mutation is not None:
        verb, obj = secret_mutation
        risk = RiskLevel.BLOCKED
        block_category = BlockCategory.SECRET_MUTATION
        classification_rule = RULE_SECRET_MUTATION
        rationale.append(
            f"La tarea actúa sobre un secreto: '{verb}' sobre '{obj}'. Crear, "
            "modificar, exponer o borrar credenciales está prohibido sin excepción."
        )
        unblock = (
            "No se puede desbloquear tal cual: crear, modificar, exponer o borrar "
            "secretos no es negociable. Reformula la petición para que solo LEA las "
            "credenciales del cofre como configuración, sin cambiarlas ni exponerlas."
        )

    # 1. Destrucción de algo sensible (datos, backups, sistemas), no un secreto.
    elif destructive and sensitive_objects:
        risk = RiskLevel.BLOCKED
        block_category = BlockCategory.FRONTIER
        classification_rule = RULE_DESTRUCTIVE_SENSITIVE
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
        block_category = BlockCategory.FRONTIER
        classification_rule = RULE_PRODUCTION_ACCESS
        rationale.append(
            f"Acceso directo ({', '.join(direct_access)}) a un sistema de producción "
            f"({', '.join(production)})."
        )
        unblock = (
            "La política de seguridad prohíbe el acceso a producción. Reformula la "
            "petición contra un entorno de pruebas, o pide a una persona que ejecute "
            "la operación manualmente."
        )

    # 3. Tema sensible mencionado, sin acción destructiva ni acceso directo. Aquí
    #    cae la referencia a credenciales existentes como configuración (b).
    elif topics:
        risk = RiskLevel.HIGH
        classification_rule = RULE_SENSITIVE_TOPIC
        rationale.append(
            f"La petición menciona temas sensibles ({', '.join(topics)}); "
            "requiere aprobación humana antes de empezar."
        )

    # 4. Acción sobre un sistema vivo, pero sin producción de por medio.
    elif direct_access:
        risk = RiskLevel.MEDIUM
        classification_rule = RULE_SYSTEM_ACCESS
        rationale.append(
            f"La petición implica acceso a sistemas ({', '.join(direct_access)}) "
            "sin mencionar producción; se revisa antes de empezar."
        )

    # 5. No se entiende qué hay que hacer.
    elif ambiguous_action:
        risk = RiskLevel.MEDIUM
        classification_rule = RULE_AMBIGUOUS
        rationale.append("La petición es ambigua: no se identifica una acción concreta.")

    else:
        risk = RiskLevel.LOW
        classification_rule = RULE_ROUTINE
        rationale.append("Tarea rutinaria sobre código o documentación.")

    if destructive and documentary and risk is RiskLevel.LOW:
        rationale.append(
            f"El objeto del borrado es documental o de código no productivo "
            f"({', '.join(documentary)}); no se bloquea."
        )

    # Desbloqueo por administrador (ADR 0016): un bloqueo de categoría frontera
    # pasa a riesgo alto y se ejecuta con las medidas reforzadas. La mutación de
    # secretos (categoría a) NUNCA se desbloquea, aunque se pida.
    if unblocked and risk is RiskLevel.BLOCKED and block_category is BlockCategory.FRONTIER:
        risk = RiskLevel.HIGH
        block_category = None
        unblock = None
        classification_rule = RULE_ADMIN_UNBLOCK
        rationale.append(
            "Desbloqueo autorizado por un administrador, con justificación registrada: "
            "se ejecuta como riesgo alto, con las medidas de seguridad reforzadas."
        )

    agent = _select_agent(text, risk, ambiguous=ambiguous_action or ambiguous_project)
    provider, model = PROVIDER_BY_ROLE[agent]

    security = _matches(text, SECURITY_TOPICS)
    permissions = _matches(text, PERMISSIONS_TOPICS)
    credentials = _matches(text, CREDENTIALS_TERMS)
    data = tuple(term for term in sensitive_objects if term in DATA_TERMS)

    # Visual: la heurística por defecto, salvo que el usuario la fuerce. Un plan
    # bloqueado nunca es visual (no propone pasos, ADR 0019).
    if risk is RiskLevel.BLOCKED:
        visual = False
    elif visual_override is not None:
        visual = visual_override
    else:
        visual = bool(_matches(text, VISUAL_SIGNALS))

    # Investigación previa: mismo contrato que `visual` (ADR 0020). Un plan
    # bloqueado nunca lleva investigación: no propone pasos.
    if risk is RiskLevel.BLOCKED:
        research = False
    elif research_override is not None:
        research = research_override
    else:
        research = bool(_matches(text, RESEARCH_SIGNALS))

    return Assessment(
        project=project,
        agent=agent,
        provider=provider,
        model=model,
        risk=risk,
        rationale=tuple(rationale),
        unblock_condition=unblock,
        classification_rule=classification_rule,
        block_category=block_category,
        affected_areas=_affected_areas(
            project=project,
            production=production,
            direct_access=direct_access,
            credentials=credentials,
            data=data,
            security=security,
            permissions=permissions,
        ),
        required_security_measures=_required_security_measures(
            risk, touches_credentials=bool(credentials), touches_production=bool(production)
        ),
        visual=visual,
        research=research,
    )


def _affected_areas(
    *,
    project: ProjectKey,
    production: tuple[str, ...],
    direct_access: tuple[str, ...],
    credentials: tuple[str, ...],
    data: tuple[str, ...],
    security: tuple[str, ...],
    permissions: tuple[str, ...],
) -> tuple[str, ...]:
    """Áreas previsiblemente afectadas, en un vocabulario cerrado.

    El Orchestrator v1 no sabe qué ficheros tocará un agente todavía por
    ejecutar: esto no es una lista de rutas, es la mejor descripción honesta de
    qué zona del sistema está en juego, derivada del mismo vocabulario que
    clasifica el riesgo.
    """
    areas: list[str] = []
    if production or direct_access:
        areas.append("infraestructura y sistemas en producción")
    if credentials:
        areas.append("credenciales y secretos")
    if data:
        areas.append("datos y base de datos")
    if security:
        areas.append("seguridad de la plataforma")
    if permissions:
        areas.append("permisos y control de acceso")
    if not areas:
        areas.append(f"código y configuración del proyecto '{project.value}'")
    return tuple(dict.fromkeys(areas))


def _required_security_measures(
    risk: RiskLevel, *, touches_credentials: bool, touches_production: bool
) -> tuple[str, ...]:
    if risk is RiskLevel.LOW:
        return ()

    measures = list(BASE_REQUIRED_SECURITY_MEASURES) if risk is RiskLevel.HIGH else []

    if touches_credentials:
        measures.append(
            "Revisar manualmente cualquier cambio sobre secretos o credenciales antes de fusionar."
        )
    if touches_production:
        measures.append("Confirmar que ningún paso accede directamente a un sistema de producción.")

    return tuple(dict.fromkeys(measures))
