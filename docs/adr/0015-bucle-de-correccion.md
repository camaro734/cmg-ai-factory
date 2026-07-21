# ADR 0015 — Bucle de corrección automática del pipeline

- Estado: aceptada
- Fecha: 2026-07-21
- Revisita: [ADR 0014](0014-pipeline.md) (pipeline del ciclo de vida),
  [ADR 0013](0013-agentes-de-rol-sobre-llm.md) (agentes de rol),
  [ADR 0010](0010-claude-code-adapter.md) (Claude Code Adapter)

## Contexto

El pipeline del ADR 0014 es una cadena lineal que **muere al primer rojo**: si
las verificaciones del catálogo no pasan, qa rechaza y el pipeline termina en
`failed`. Un test rojo es, la mayoría de las veces, un fallo que el propio
developer sabe arreglar en cuanto ve qué reventó —un import que falta, un tipo
mal puesto, un caso que no contempló—. Obligar a una persona a replanificar la
tarea entera para eso desperdicia el trabajo ya hecho: el workspace ya tiene el
grueso del cambio, solo le falta el último ajuste.

Este ADR añade un **bucle de corrección**: cuando qa rechaza, el pipeline no
muere; reinvoca al developer sobre el **mismo workspace** con la tarea original
más los fallos concretos, y repite seguridad → verificaciones → qa sobre el
resultado. Hasta dos rondas por defecto.

## Decisión

### Un test rojo no es un veto: solo el rojo entra al bucle

La distinción es el corazón de este ADR. Un **test rojo** describe un estado del
código que **puede cambiar** si el código cambia: es reparable por naturaleza.
Un **veto de seguridad** describe una decisión **vinculante** de un agente de rol
(ADR 0013) —un secreto en claro, un acceso a producción, un comando
destructivo—: su naturaleza no es "todavía no pasa", es "esto no debe salir".
Reintentar un veto sería pedirle al developer que "arregle" el hecho de que
seguridad lo rechazó, lo que invita justo a la clase de evasión que seguridad
existe para frenar.

Por eso:

- **qa rechaza (verificaciones en rojo) → entra al bucle de corrección.**
- **Un veto de seguridad NUNCA entra al bucle.** Es una parada definitiva
  (`security_vetoed`), exactamente como en el ADR 0014, ocurra en la ronda
  inicial o dentro de una ronda de corrección.

Las demás paradas duras del ADR 0014 **siguen siendo duras** y no entran al
bucle, por la misma razón que un veto: no son "un test rojo".

- Un **timeout del developer** (regla dura del ADR 0014) termina en `failed`.
- Un **fallo del developer** (código de salida distinto de cero) termina en
  `failed`.
- Un **fallo de preflight** o de la **preparación de dependencias** de las
  verificaciones termina en `failed`: es la cadena de herramientas que no
  responde, no un test rojo; misma naturaleza que el preflight del ADR 0014.
- Un **diff no calculable** o un **veredicto de seguridad ilegible** fallan
  cerrado, sin degradarse a un visto bueno (ADR 0013).

### El bucle

Sobre una ronda inicial que ya recorrió preparar → preflight → developer →
seguridad → verificaciones → qa (ADR 0014), cuando qa rechaza:

```
ronda de corrección N (N = 1..AFA_PIPELINE_MAX_REPAIRS):
  developer (corrección) → seguridad → verificaciones → qa
  · developer: MISMO workspace, prompt = tarea original + fallos concretos de la
    ronda anterior (salida redactada de las verificaciones que fallaron + veredicto
    de qa) + instrucción de diagnosticar y corregir SIN rehacer el trabajo.
  · seguridad: re-evalúa el diff acumulado. Un veto aquí = parada definitiva.
  · verificaciones + qa: si pasan, el pipeline continúa a revisor → entrega →
    awaiting_approval. Si no, se intenta otra ronda.
```

Agotadas las rondas sin verde, el pipeline termina en `failed` con el **historial
completo** de intentos persistido y consultable.

### Cuántas rondas

`AFA_PIPELINE_MAX_REPAIRS` (por defecto **2**) fija el máximo de rondas de
corrección. `0` desactiva el bucle: el pipeline vuelve al comportamiento del ADR
0014 (qa rojo → `failed` de inmediato). El techo se acota (0..5) por la misma
prudencia que el resto de la configuración: cada ronda gasta presupuesto y
tiempo del developer, y un bucle sin freno no es una funcionalidad, es un agujero
de coste.

### Coste bajo control

Cada ronda de corrección es una invocación del developer más, con **el mismo
techo `AFA_AGENT_MAX_BUDGET_USD` por ronda** que la ronda inicial: el bucle no
afloja el presupuesto, lo repite. El **coste acumulado** —la suma de los topes
asignados a cada invocación del developer, inicial más correcciones— se persiste
en el registro del pipeline (`budget_usd`) y es visible por API y en la UI. No se
mide el gasto real (el ejecutor del agente no lo reporta, ADR 0010): se persiste
el presupuesto asignado, que es el límite que de verdad acota el coste.

### Persistencia por rondas

Cada ronda de corrección se persiste como un **intento numerado** (`attempt`,
desde 1) en el registro del pipeline (`repairs`), con sus propias fases
(developer, seguridad, verificaciones, qa) y su salida tipada, igual que la ronda
inicial guarda las suyas en el nivel superior del `PipelineRun` (ADR 0014). El
nivel superior **sigue reflejando la ronda inicial** (round 0): no se sobrescribe,
para que el historial sea honesto —"la ronda inicial falló en qa, la corrección 1
lo arregló"—. El campo `resolved_attempt` indica en qué ronda se logró el verde
(`0` = inicial, `N` = corrección N) o `None` si nunca se logró.

Fiel al ADR 0014, **no se persiste la salida cruda** de ningún proceso: la salida
de las verificaciones que fallaron viaja **solo** dentro del prompt de corrección
(que, como todo prompt, no se guarda) y ya redactada por `output_safety`. El
registro guarda, como siempre, el estado de cada verificación, no su salida.

### Reintentar como ejecución nueva

Cuando un pipeline termina en `failed` o `security_vetoed`, la UI ofrece
**"Reintentar como ejecución nueva"**: replanifica automáticamente la **misma
descripción** como una petición nueva (nuevo `work_request_id`) y relanza el
pipeline, sin obligar al usuario a reescribir la tarea. Es la vía correcta —y la
única— para volver a intentar un pipeline agotado o vetado: el motor no reanuda
una ejecución terminal (ADR 0014), así que reintentar **siempre** es una petición
nueva. La descripción vive en el cliente (ADR 0013): el backend no la persiste, y
este botón no la introduce en ningún registro.

## Por qué a este nivel y no en otro sitio

El bucle vive en `RunPipeline` (el motor de orquestación del ADR 0014), no en un
agente de rol ni en el Claude Code Adapter. Ningún agente de rol gana capacidades
por participar: seguridad y revisor siguen solo leyendo su contexto y devolviendo
datos, y el developer sigue siendo el Claude Code Adapter sin `Bash` ni git (ADR
0010). El pipeline reinvoca al developer construyendo un **prompt** nuevo —tarea
original + fallos— con `agent_prompt.build_repair_prompt`, función pura, y reusa
la misma invocación blindada (`agent_target`), el mismo `argv` fijo y el mismo
`cwd` ya comprobado por cinco vías: lo único que cambia entre rondas es el texto
del prompt y el identificador del `AgentRunRecord`.

## Puertos y compatibilidad

- **Ningún puerto cambia de firma.** `PipelineRegistry`, `AgentExecutor`,
  `RoleAgent`, `GitPublisher`/`GitProvider` mantienen su contrato. El único
  parámetro nuevo de `RunPipeline.__init__` es `max_repairs: int`, un entero de
  configuración, no un puerto.
- El `PipelineRun` **crece** con tres campos (`repairs`, `resolved_attempt`,
  `budget_usd`), todos con valor por defecto: un registro del ADR 0014 se lee sin
  cambios (`repairs=()`, `resolved_attempt=None`, `budget_usd=0.0`). La tabla
  `pipeline_runs` suma tres columnas por migración de Alembic; el almacén JSON
  las escribe y las tolera ausentes al leer. Un único cuerpo de tests de contrato
  sigue corriendo contra ambos backends (ADR 0012).
- La `AgentInvocation` de cada ronda de corrección se deriva de la inicial
  cambiando **solo el prompt** (`dataclasses.replace`): el `argv` blindado, el
  `cwd` comprobado y el techo de presupuesto son los mismos.

## Consecuencias

**A favor**: un test rojo deja de tirar a la basura el trabajo del developer; la
fábrica se autocorrige hasta dos veces antes de rendirse; cada ronda queda
persistida y visible con su coste; la distinción veto/rojo queda grabada en el
motor —un veto nunca se "reintenta"—; y reintentar un pipeline agotado es un clic,
no un formulario que rellenar de nuevo.

**En contra**: hay más estado que mantener (tres campos y tres columnas) y más
caminos que probar; un bucle mal acotado costaría dinero, por eso el techo es
configurable, pequeño por defecto y con un máximo duro; y el coste que se
persiste es el presupuesto asignado, no el gasto real, porque el ejecutor del
agente no reporta ese gasto (limitación heredada del ADR 0010). Todas son
consecuencias buscadas.
