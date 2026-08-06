# ADR 0020 — El rol Investigador y la fase de investigación previa aprobable

- Estado: aceptada
- Fecha: 2026-07-23
- Revisita: [ADR 0013](0013-agentes-de-rol-sobre-llm.md) (agentes de rol),
  [ADR 0014](0014-pipeline.md) (pipeline del ciclo de vida),
  [ADR 0018](0018-equipo-editable.md) (equipo editable),
  [ADR 0019](0019-rol-disenador-y-fase-de-diseno.md) (fase aprobable de diseño)

## Contexto

Para tareas que exigen decidir antes de programar —qué librería usar, qué
enfoque seguir, qué errores comunes evitar— la fábrica saltaba directo a la
implementación: el developer decidía sobre la marcha, sin fuentes y sin que una
persona pudiera validar el criterio. Este ADR añade un **rol Investigador** y
una **fase de investigación opcional y aprobable** al PRINCIPIO del pipeline,
antes del diseño y del developer: el Investigador produce un **informe
estructurado** (hallazgos con fuente, recomendaciones, riesgos, descartes) que
una persona aprueba, amplía o salta. En tareas sin la fase el pipeline no
cambia en absoluto.

## Decisión

### El empleado: un agente de rol con UNA capacidad nueva y acotada

El Investigador es un agente de rol sobre LLM (ADR 0013): recibe un contexto
tipado y devuelve un dato tipado, `ResearchReport(findings, recommendations,
risks, discarded, used_web_search, queries_used, limitations)`. Nada de prosa
libre como contrato: cada hallazgo es un `ResearchFinding(claim, relevance,
source_url)` con su URL de origen registrada (o `None` si viene del
conocimiento del modelo o de la documentación interna).

- Se declara en `agents/researcher/agent.yaml` (`execution: llm_provider`,
  `provider: anthropic`, `model: claude-sonnet-4-6`) con su `prompt.md`
  versionado, y es editable desde la pestaña Equipo como los demás (ADR 0018).
- Implementa —junto a `RoleAgent[ResearchReport]`— el contrato
  `ResearchInvestigator.investigate(context, *, feedback, previous_report,
  project_briefing, internal_docs)`, del mismo modo que el Diseñador implementa
  `MockupDesigner` (ADR 0019). El pipeline depende de ese contrato.
- Valida su salida con **pydantic y un único reintento**, como el CTO; agotado
  el reintento, `RoleAgentError`. Nunca se acepta un informe no validado, y
  nunca uno vacío (sin un solo hallazgo ni recomendación).
- **No escribe código ni ficheros**: el guard estructural
  `test_role_agents_no_side_effects` lo cubre igual que al resto, y su módulo
  (más `research_safety` y el puerto de búsqueda) entra en la allowlist.

La restricción del ADR 0013 ("la única ventana al mundo es un `LLMProvider`")
se **amplía deliberadamente y solo para este rol** con una segunda ventana de
solo lectura: el puerto de búsqueda web. Es la única excepción, está tipada, y
no otorga ninguna capacidad de escritura.

### La capacidad de búsqueda: un puerto nuevo, credencial del cofre

`domain/ports/web_search.py` (nuevo; ningún puerto existente cambia): `search
(query, max_results) -> tuple[WebSearchResult, ...]`, donde cada resultado es
título, URL http(s) y extracto — **datos**, nunca páginas ni navegación.

- El adaptador real es **Brave Search**
  (`infrastructure/search/brave_search.py`), elegido frente a Tavily porque su
  API es un GET con cabecera de autenticación: encaja con el probador de
  conexión genérico del panel sin excepciones, y su plan gratuito basta.
- La credencial vive en el **cofre del panel** (`provider_id=brave_search`,
  tarjeta nueva en Proveedores, `AuthStyle` nuevo para su cabecera
  `X-Subscription-Token`) y se resuelve de forma **perezosa** en cada búsqueda,
  como las claves de los LLM: alta/rotación surten efecto sin reiniciar.
- **Sin credencial no se finge**: `WebSearchUnavailableError`, y el
  Investigador degrada a trabajar solo con conocimiento del modelo,
  declarándolo en `limitations` del informe. `used_web_search` y `queries_used`
  los fija el **agente** con lo que de verdad ejecutó, no el modelo.
- Acotado: máximo de búsquedas por informe (`AFA_RESEARCH_MAX_QUERIES`, por
  defecto 8, techo duro 20; el tope se aplica en código, no se confía al
  modelo) y timeout propio por búsqueda
  (`AFA_RESEARCH_SEARCH_TIMEOUT_SECONDS`, por defecto 15 s).
- La documentación interna del proyecto (README, `docs/*.md`) la lee el
  **pipeline** por un puerto aparte (`ProjectDocsReader`, solo lectura,
  acotado) y viaja al agente como dato de su contexto: el agente sigue sin
  poder abrir un fichero.

### Seguridad: el contenido de internet son DATOS, y Seguridad puede vetar

Tres defensas independientes sobre todo lo recuperado:

1. **Saneado** (`domain/services/research_safety.py`, puro): sin HTML activo
   (los bloques `<script>/<style>/<iframe>…` caen enteros; el resto de
   etiquetas se eliminan conservando el texto), sin caracteres de control,
   longitud acotada por fuente, redactado por `output_safety`, URLs validadas
   (solo http/https, acotadas) y **los delimitadores reservados `<<<...>>>`
   rotos**, para que un texto recuperado no pueda cerrar su propio bloque. Se
   aplica a los resultados de búsqueda antes de entrar en el prompt del
   Investigador Y a cada campo del informe aunque el modelo lo firme como suyo.
2. **Delimitación**: el informe entra en los prompts de los demás agentes
   (CTO, Diseñador, Developer, Revisor) únicamente dentro de
   `research_safety.untrusted_block`: un aviso explícito de MATERIAL EXTERNO NO
   CONFIABLE con la instrucción de no obedecer nada de su contenido, entre los
   delimitadores `<<<INVESTIGACION>>>`. Como en el ADR 0010, es mitigación; la
   garantía es que ningún agente de rol tiene herramientas de escritura.
3. **Auditoría vinculante**: antes de esperar aprobación, el agente de
   Seguridad recibe el informe renderizado (`ResearchAuditor.audit_research`,
   tercera capacidad del mismo agente) y puede **vetarlo** con dos tipos de
   hallazgo nuevos del conjunto cerrado: `prompt_injection` y
   `untrusted_source`. Un veto detiene el pipeline en `security_vetoed` con
   los hallazgos persistidos, como cualquier otro veto; una auditoría ilegible
   **falla cerrado** (el pipeline acaba en `failed`, jamás en un visto bueno).

### La clasificación `research`

`research` es una propiedad del plan, **server-authoritative**, con el mismo
contrato exacto que `visual` (ADR 0019): heurística determinista
(`RESEARCH_SIGNALS`: "compara", "evalúa", "alternativas", "mejores
prácticas"…), estimación informativa del CTO por tarea
(`ProposedTask.research`, re-evaluada siempre por el planner), y el toggle
"Investigar antes" del planificador (`WorkRequest.research_override`, una
preferencia, no un dato de confianza). No entra en la huella del plan, por las
mismas razones que `visual`; se persiste en `ExecutionRecord.research`. Un
plan bloqueado nunca lleva investigación.

### La fase en el pipeline: la PRIMERA pausa que suelta el bloqueo

En una ejecución con `research`, el pipeline recorre `preparar → preflight →
**investigación**` y se detiene en `awaiting_research_approval`, soltando el
bloqueo global — la misma mecánica de pausa reanudable del ADR 0019, con sus
mismas razones—. Tres endpoints de reanudación, cada uno un trabajo en segundo
plano que vuelve a tomar los bloqueos:

- **Aprobar investigación** → el informe viaja como contexto: al **Diseñador**
  (si la tarea también es visual, la fase de diseño va DESPUÉS y el pipeline
  volverá a pausarse en `awaiting_design_approval`), al **Developer** (bloque
  no confiable en su prompt) y al **Revisor** (que cita "investigación
  aprobada en la ronda N" en su informe). El CTO recibe el mismo bloque por
  contrato (`RoleAgentContext.research_report`) cuando un flujo se lo pase; en
  el pipeline actual el CTO actúa antes de que exista el informe, así que hoy
  no lo consume ningún camino vivo.
- **Pedir más** (texto libre) → el Investigador amplía el informe anterior;
  ronda nueva (que vuelve a pasar por la auditoría de Seguridad) y de vuelta a
  `awaiting_research_approval`. Máximo `AFA_MAX_RESEARCH_ROUNDS` (por defecto
  **2**) rondas: agotadas, solo cabe aprobar o saltar.
- **Saltar** → el pipeline continúa sin informe, idéntico a una tarea sin la
  fase a partir de ahí.

Como la fase de diseño, la investigación **no** entra en
`PIPELINE_PHASE_ORDER`: vive en un campo propio `PipelineRun.research`
(`ResearchPhase` con sus `rounds`, `approved_round` y estado, incluido
`vetoed`). El orden canónico de las ocho fases del ADR 0014 queda intacto y un
registro anterior se sigue leyendo sin cambios.

### Estados, persistencia y compatibilidad

- Estado de ejecución nuevo `awaiting_research_approval` (con workspace), tres
  aristas nuevas (`running_pipeline ⇄ awaiting_research_approval`, y `→
  failed`), ninguna existente cambia. Sobrevive a un reinicio:
  `reconcile_interrupted_pipelines` solo toca `running_pipeline`.
- Migración de Alembic: columna `research` (Boolean, nullable) en
  `executions` y columna `research` (JSONB, nullable) en `pipeline_runs`,
  escritas y leídas por los dos backends (JSON y PostgreSQL, ADR 0012) y
  toleradas ausentes al leer un registro anterior.
- Una instancia sin el Investigador cableado responde **409** a una ejecución
  con `research` (síncrono, antes de tomar bloqueos), no un pipeline que nace
  para morir en background.

## Consecuencias

**A favor**: las decisiones técnicas se toman con fuentes revisables antes de
gastar el tiempo del developer; el informe queda persistido, visible en la
vista de pipeline (fuentes enlazadas) y citado por el Revisor; sin credencial
de búsqueda la fase sigue funcionando y lo dice; y el contenido de internet
entra a la fábrica por un único embudo saneado, delimitado y auditado por
Seguridad con poder de veto. Las tareas sin la fase no cambian en nada.

**En contra**: el rol Investigador rompe —de forma acotada y tipada— la
invariante "solo un LLMProvider como ventana al mundo" del ADR 0013, y eso
exige mantener el puerto de búsqueda tan estrecho como está; hay más estado
que mantener (un estado de ejecución, un estado de pipeline, dos columnas) y
una segunda pausa humana encadenable con la de diseño, con más caminos de
reanudación que probar; y una auditoría LLM sobre contenido malicioso es
mitigación probabilística: la defensa dura sigue siendo el saneado más la
ausencia de herramientas de escritura. Todas son consecuencias buscadas.
