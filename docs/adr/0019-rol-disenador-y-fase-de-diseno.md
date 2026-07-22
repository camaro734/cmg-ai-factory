# ADR 0019 — El rol Diseñador y la fase de diseño aprobable

- Estado: aceptada
- Fecha: 2026-07-22
- Revisita: [ADR 0013](0013-agentes-de-rol-sobre-llm.md) (agentes de rol),
  [ADR 0014](0014-pipeline.md) (pipeline del ciclo de vida),
  [ADR 0015](0015-bucle-de-correccion.md) (bucle de corrección),
  [ADR 0018](0018-equipo-editable.md) (equipo editable)

## Contexto

El pipeline (ADR 0014) va del developer a la entrega sin ninguna parada donde una
persona pueda opinar sobre **cómo se verá** un cambio de interfaz antes de que se
escriba una sola línea. Para tareas visuales —una pantalla nueva, un rediseño,
un componente— eso invierte el orden natural del trabajo: primero se implementa y
solo al final, en el Pull Request, se descubre que la apariencia no era la
esperada, cuando corregirla ya cuesta rehacer código.

Este ADR añade un **rol Diseñador** y una **fase de diseño opcional y aprobable**
que se inserta *antes* del developer en las tareas visuales: el Diseñador produce
un **mockup** —un único HTML autocontenido— que una persona aprueba, itera o
salta antes de que el developer implemente. En tareas no visuales el pipeline no
cambia en absoluto.

## Decisión

### El empleado: un agente de rol más, sin capacidades nuevas

El Diseñador es un agente de rol sobre LLM (ADR 0013): recibe un contexto tipado
y devuelve un dato tipado, `HtmlMockup(html, notes)`. No escribe código de la
aplicación ni toca el workspace; su única ventana al mundo es un `LLMProvider`.
El guard estructural `test_role_agents_no_side_effects` lo cubre igual que al
resto, y su módulo entra en la allowlist.

- Se declara en `agents/designer/agent.yaml` (`execution: llm_provider`,
  `provider: anthropic`, `model: claude-sonnet-4-6`) con su `prompt.md`
  versionado, que **incrusta los tokens del sistema de diseño** (teal `#5EC9B7`,
  navy `#1e2a44`, Poppins/Inter) porque el agente no puede leer el `globals.css`
  del repositorio destino: es de solo lectura de su contexto.
- Su proveedor/modelo son editables desde la pestaña Equipo como los demás
  (ADR 0018): no está en la lista de roles con proveedor bloqueado.
- Su contrato de salida se valida y, como el CTO, se **reintenta una vez** ante
  una respuesta ilegible; agotado el reintento se lanza `RoleAgentError`. Nunca
  se acepta un mockup no validado.

Como el Diseñador itera sobre peticiones de cambio, implementa —junto a
`RoleAgent[HtmlMockup]`— un segundo contrato `MockupDesigner.design(context, *,
feedback, previous_html, project_briefing)`, del mismo modo que el CTO implementa
`RoleAgent` y `RequestRefiner`. El pipeline depende de ese contrato.

### Seguridad del mockup: se valida en el backend y se aísla en el frontend

El HTML de un mockup es contenido generado; se somete a **dos** defensas
independientes:

1. **Validación en backend**, fail-closed, en un servicio de dominio puro nuevo
   (`domain/services/mockup_safety.py`). Rechaza `<script>`, manejadores `on*=`,
   `javascript:`, y cualquier **recurso externo** (`src`/`href`/`url(...)` que
   apunte a la red, `//host`, `<iframe>`, `<object>`, `<embed>`, `<link>`,
   `<base>`, `<meta http-equiv>`). Un mockup que no pasa cuenta como respuesta no
   válida del modelo (se reintenta; si insiste, `RoleAgentError`).
2. **Aislamiento en frontend**: el mockup se renderiza SIEMPRE dentro de un
   `<iframe sandbox>` estricto (sin `allow-scripts`, sin formularios activos, sin
   navegación), vía `srcDoc`. La validación de backend es defensa en
   profundidad; la barrera real es el sandbox, igual que en el prompt del
   developer la barrera real son las herramientas que no se le dan (ADR 0010).

### La clasificación visual

`visual` es una propiedad del plan, **server-authoritative**:

- La **heurística** determinista de `planning_rules` la deduce de un vocabulario
  cerrado nuevo (`VISUAL_SIGNALS`), del mismo modo que ya deduce el agente o el
  riesgo (ADR 0004). Convive con el planner: no lo sustituye.
- El **CTO**, al descomponer una petición ambigua, puede estimarla por tarea
  (`ProposedTask.visual`); esa estimación es informativa y el planner
  determinista tiene la última palabra al re-evaluar cada tarea, como con el
  riesgo (ADR 0013).
- El **usuario** puede forzarla con un toggle "Tarea visual" en el planificador.
  Viaja como `WorkRequest.visual_override: bool | None` (una **preferencia**, no
  un dato de confianza): `None` deja decidir a la heurística; `True`/`False` la
  fuerza.

`visual` **no entra en la huella del plan** (`plan_fingerprint`): cambiarla no
tiene impacto de seguridad —solo añade o quita una fase de diseño que es un
agente de solo lectura y un render aislado—, así que no hay motivo para invalidar
las huellas de los clientes ni versionar la receta (ADR 0008). El valor
autoritativo lo calcula siempre el servidor al re-planificar; se persiste en
`ExecutionRecord.visual` para que el pipeline —que no re-planifica— lo lea.

### La fase en el pipeline: pausa que suelta el bloqueo

En una ejecución visual, el pipeline recorre `preparar → preflight → **diseño**`
y se **detiene** en un estado nuevo `awaiting_design_approval`, soltando el
bloqueo global. Esto es deliberado y coherente con el ADR 0014: una espera humana
puede durar horas, y el pipeline no puede retener el bloqueo global —no
reentrante, exclusivo— mientras tanto. La pausa termina el trabajo en segundo
plano y libera los bloqueos, exactamente como `awaiting_approval` deja el Pull
Request listo y espera (ADR 0017).

La reanudación es una intervención humana por tres endpoints nuevos, cada uno un
trabajo en segundo plano que vuelve a tomar los bloqueos:

- **Aprobar diseño** → el mockup aprobado viaja al developer como parte de su
  prompt ("implementa fielmente este diseño", delimitado como DATOS) y el
  pipeline continúa `developer → seguridad → verificaciones → qa → [corrección]
  → revisor → entrega → awaiting_approval` (ADR 0014/0015 intactos).
- **Pedir cambios** (texto libre) → el Diseñador itera sobre el mockup anterior
  con ese feedback; se persiste una ronda nueva y se vuelve a
  `awaiting_design_approval`. **Máximo `AFA_MAX_DESIGN_ROUNDS` (por defecto 3)
  rondas**: agotadas, solo cabe aprobar o saltar.
- **Saltar diseño** → el pipeline continúa sin mockup, idéntico a una tarea no
  visual a partir del developer.

La fase de diseño **no** entra en `PIPELINE_PHASE_ORDER`: se representa en un
campo propio `PipelineRun.design` (como `report` o `security`), con su propio
estado y sus rondas. Es deliberado: el orden canónico de las ocho fases del ADR
0014 y su invariante exacta quedan **intactos**, así que un registro de pipeline
anterior se sigue leyendo sin cambios. Una tarea no visual simplemente no tiene
`design` (`None`).

### Estados y transiciones

Se añade un estado de ejecución `awaiting_design_approval` (con workspace, como
los demás estados posteriores a `prepared`) y tres aristas, sin tocar ninguna de
las existentes:

```
running_pipeline ──> awaiting_design_approval      (mockup listo, espera humana)
awaiting_design_approval ──> running_pipeline       (aprobar / pedir cambios / saltar)
awaiting_design_approval ──> failed                 (error del diseñador o interrupción)
```

`awaiting_design_approval` **no es terminal**: a diferencia de `awaiting_approval`,
la máquina sí vuelve a entrar (por decisión humana). Sobrevive a un reinicio del
backend porque no hay trabajo vivo mientras espera: `reconcile_interrupted_pipelines`
solo toca `running_pipeline` (ADR 0014), así que una ejecución que esperaba
diseño sigue esperándolo tras un reinicio, lista para aprobar/saltar/iterar.

### Persistencia

El mockup y sus iteraciones se persisten en el registro del pipeline: una columna
`design` (JSONB) nueva en `pipeline_runs`, con su migración de Alembic, escrita y
leída por los dos backends (JSON y PostgreSQL, ADR 0012), tolerada ausente al
leer un registro anterior. `PipelineRun.design` es un `DesignPhase` con sus
`rounds` (cada una: número, HTML ya validado, nota de diseño, feedback que la
originó), `approved_round` y `skipped`. Es el mismo criterio que el informe del
revisor (ADR 0014): un artefacto legible se guarda; un prompt o una salida cruda,
no.

`ExecutionRecord.visual` suma una columna a `executions`, en la misma migración,
con valor por defecto `False`: un registro anterior se lee sin cambios.

El informe del revisor menciona en qué ronda se aprobó el diseño ("diseño
aprobado en la ronda N"): se le pasa como resumen en su contexto.

## Consecuencias

**A favor**: una tarea visual se aprueba por su apariencia antes de gastar el
tiempo del developer; el mockup queda persistido y visible en la vista del
pipeline y en el informe del revisor; el Diseñador sale solo en la pestaña Equipo
desde el catálogo real (ADR 0018) y es editable como los demás; y el mockup se
valida en backend y se aísla en un iframe sandbox, con dos defensas
independientes. Las tareas no visuales no cambian en nada.

**En contra**: hay más estado que mantener (un estado de ejecución, un estado de
pipeline, una columna en dos tablas) y más caminos de reanudación que probar; el
pipeline gana tres endpoints de reanudación que vuelven a tomar el bloqueo, con
el mismo cuidado de no reentrar en él que el resto del motor; y una pausa humana
que sobrevive a reinicios exige que la fase de diseño no retenga el bloqueo,
igual que la aprobación de la entrega. Todas son consecuencias buscadas.
</content>
</invoke>
