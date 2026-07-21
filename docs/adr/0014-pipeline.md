# ADR 0014 — Pipeline del ciclo de vida completo

- Estado: aceptada (el desenlace de un qa en rojo lo revisa el
  [ADR 0015](0015-bucle-de-correccion.md): ya no muere el pipeline sin más, entra
  un bucle de corrección automática antes de rendirse)
- Fecha: 2026-07-21
- Revisita: [ADR 0008](0008-execution-engine.md) (motor de ejecuciones),
  [ADR 0009](0009-command-runner.md) (Command Runner),
  [ADR 0010](0010-claude-code-adapter.md) (Claude Code Adapter),
  [ADR 0013](0013-agentes-de-rol-sobre-llm.md) (agentes de rol)

## Contexto

Hasta aquí, cada pieza del flujo de `AGENTS.md` existía por separado y se
invocaba a mano: preparar un workspace (ADR 0008), lanzar comandos del catálogo
(ADR 0009), poner al developer a trabajar (ADR 0010), y los agentes de rol —CTO,
seguridad, revisor— sobre LLM (ADR 0013). El propio ADR 0013 dejó explícito que
**el motor que orqueste el ciclo completo** quedaba fuera de su alcance.

Este ADR es ese motor: un caso de uso `RunPipeline` que encadena, sobre una
ejecución **preparada**, todas las fases del flujo obligatorio y termina en
`awaiting_approval`, donde **solo una persona** puede continuar fusionando el
Pull Request.

## Decisión

Un pipeline que corre **en segundo plano** (fase de ejecuciones en background del
ADR 0010) sobre una ejecución en estado `prepared`:

```
preparar workspace → preflight (Command Runner) → developer (Claude Code Adapter)
  → seguridad (agente de rol, sobre el diff real del workspace)
  → verificaciones del catálogo (lint/typecheck/test/build si se declaran)
  → qa (evalúa los resultados) → revisor (informe en reports/ y en el registro)
  → entrega (commit + push + Pull Request, SOLO si AFA_DELIVERY_ENABLED)
  → awaiting_approval
```

| Operación | Endpoint | Permiso |
|---|---|---|
| Lanzar | `POST /api/v1/executions/{id}/pipeline` | `run:agent` |
| Consultar | `GET /api/v1/executions/{id}/pipeline` | `read:executions` |

El `POST` devuelve **202** con el registro en `running` en cuanto nace; el estado
y las fases se consultan por `GET`. **Ninguna petición HTTP queda abierta durante
los quince minutos del developer.**

## Fases

Cada fase deja en el registro su estado (`pending → running → succeeded | failed |
skipped | vetoed`) y sus marcas de tiempo. La **salida tipada** de cada fase vive
en los campos de nivel superior del `PipelineRun`, con la misma forma que la
entrega guarda sus fases minimalistas y sus `command_results` aparte (ADR 0011):

- **prepare_workspace** — confirma que la ejecución está preparada y que su
  workspace es un worktree gestionado. La contención (las cinco comprobaciones
  del ADR 0009) se reutiliza tal cual, no se reimplementa.
- **preflight** — un comando del catálogo (`lint`, si se declara; si no, se
  salta) sobre el workspace recién preparado: un control barato que confirma que
  la cadena de herramientas responde antes de gastar hasta quince minutos en el
  developer.
- **developer** — el Claude Code Adapter (ADR 0010) sobre el workspace. Persiste
  un `AgentRunRecord` visible por la API de agent-runs. **Un timeout del developer
  termina el pipeline en `failed`** (regla dura).
- **seguridad** — el agente de rol de seguridad (ADR 0013) sobre el **diff real
  del árbol de trabajo** —el developer deja el workspace sucio a propósito, sin
  commit—. **Un veto es vinculante y detiene el pipeline** (`security_vetoed`),
  con los hallazgos persistidos y visibles por API. Si el diff no se puede
  calcular, o el veredicto no es legible, el pipeline **falla cerrado**: nunca se
  degrada a un visto bueno por defecto.
- **verificaciones** — los comandos que el catálogo declara (`lint`, `typecheck`,
  `test`, `build`), con su preparación de dependencias, por el mismo camino que el
  Command Runner y la entrega (mismos `verification_rules`, `preparation_rules`,
  `command_target`, plazos del dominio). Recoge un resultado tipado por comando.
- **qa** — evaluación determinista de esos resultados: si alguno no pasó, el
  pipeline termina en `failed`. No es un agente de rol sobre LLM (ese quedó fuera
  de alcance, ADR 0013): es una regla pura.
- **revisor** — el agente de rol revisor (ADR 0013) redacta el informe markdown,
  ya redactado (`output_safety`), que se guarda en `reports/` **y** en el registro
  del pipeline.
- **entrega** — commit + push + Pull Request, reutilizando los puertos
  `GitPublisher`/`GitProvider` y los textos deterministas de `delivery_rules`
  (ADR 0011). **Solo si `AFA_DELIVERY_ENABLED`.** Desactivada, la fase se
  **salta** y el pipeline termina igualmente en `awaiting_approval` **sin ningún
  efecto externo**.

### Por qué orquesta a bajo nivel y no reutiliza los casos de uso con bloqueo

El pipeline sostiene el bloqueo de la ejecución y el bloqueo global durante todo
su recorrido —igual que `RunClaudeAgent.start`—, y además mueve la ejecución a
`running_pipeline`. Son **dos defensas** que impiden que un comando, un agente o
una entrega se solapen sobre el mismo workspace: el bloqueo de fichero (409
`LOCKED`) y el estado de la ejecución (los otros endpoints exigen `prepared`, así
que ven 409 en cuanto el pipeline arranca).

Precisamente por sostener el bloqueo, el pipeline **no reentra** en `RunCommand`,
`RunClaudeAgent` ni `PublishExecution`: volverían a tomar el mismo bloqueo de
fichero (no reentrante) y se bloquearían a sí mismos. En su lugar reutiliza los
**servicios de dominio** que ellos usan (`agent_target`, `command_target`,
`verification_rules`, `preparation_rules`, `delivery_rules`, `output_safety`,
`agent_run_rules`), donde vive toda la lógica sensible —contención de rutas,
`argv` fijo, redacción de la salida, entorno blindado—. Lo que se orquesta aquí es
el pegamento; lo que protege sigue siendo compartido, no duplicado.

## Estados de la ejecución

Se añaden tres estados **sin romper** los siete anteriores ni sus transiciones
validadas (ADR 0008). La tabla `execution_rules.ALLOWED_TRANSITIONS` crece con:

```
prepared ──> running_pipeline ──┬──> awaiting_approval   (entrega lista o desactivada)
                                 ├──> security_vetoed     (veto de seguridad)
                                 └──> failed              (fallo, timeout, interrupción)
```

- `prepared` **deja de ser terminal**, pero solo hacia `running_pipeline` (sigue
  pudiendo cancelarse; esa arista no se toca).
- `running_pipeline` acaba de tres maneras, sin arista de vuelta: reintentar exige
  un `work_request_id` nuevo, como en todo el motor.
- `awaiting_approval` y `security_vetoed` son **terminales para la máquina**.

El test exhaustivo que recorría las combinaciones de estados se amplía con las
cuatro transiciones nuevas; ninguna de las siete anteriores cambia.

## Decisión de reanudación: no se reanuda, se falla limpio

**La reanudación segura no es viable con el diseño actual, así que no se
implementa.** Los motivos son concretos, no una comodidad:

1. El developer es un subproceso de Claude Code que **muere con el backend**: no
   hay punto de control desde el que continuar, y el workspace queda a medias.
2. Reejecutar al developer sobre un workspace ya sucio **no es idempotente**: se
   trabajaría sobre cambios a medio hacer.
3. Los bloqueos son de fichero, exclusivos y **sin borrado automático de
   huérfanos** (ADR 0009, ADR 0010): un bloqueo que sobrevive a una caída lo
   resuelve una persona, no el arranque.

Es el mismo criterio que el ADR 0008 aplicó a una ejecución colgada en
`preparing_workspace`: no se recupera a ciegas.

Lo que **sí** se garantiza, porque la tarea lo exige como mínimo: tras un reinicio,
una ejecución a mitad de pipeline queda en **`failed` limpio y consultable con la
última fase completada**. Al arrancar, `reconcile_interrupted_pipelines` recorre
las ejecuciones en `running_pipeline` —que, por definición de proceso nuevo,
murieron con el anterior—, las transiciona a `failed` con un motivo auditable, y
cierra su registro de pipeline marcando la fase que quedó en curso y saltando las
posteriores. Es idempotente y seguro: la plataforma escucha solo en `127.0.0.1`
(ADR 0002) y un bloqueo global impide más de un pipeline a la vez, así que al
arrancar **no hay ninguno vivo** al que el barrido pudiera pisar. El bloqueo
huérfano que quedara **no** se borra aquí: eso sigue siendo decisión de una persona.

Persistir el estado por fases es lo que hace esto posible: cada fase se escribe en
la capa de persistencia (JSON por defecto, PostgreSQL con `AFA_DATABASE_URL`,
ADR 0012) **antes y después** de ejecutarse, así que una caída deja el rastro en
`running` y la reconciliación sabe exactamente dónde quedó.

## Por qué el humano sigue siendo el único que fusiona

`awaiting_approval` es terminal **para la máquina**: no hay ninguna transición que
salga de él en la tabla del motor. La única forma de continuar es que una persona
fusione el Pull Request, un acto que ocurre **fuera** de la plataforma (en la
forja) y que ningún agente, ni el pipeline, puede provocar. Es el límite no
negociable de `AGENTS.md` —"ningún agente hace merge, push a `main` ni despliega"—
llevado a la máquina de estados: el pipeline puede dejar todo listo para una
persona, nunca dar el último paso por ella.

Consecuencia buscada: con la entrega desactivada, el pipeline termina en
`awaiting_approval` **sin haber tocado el remoto**; con la entrega activada, deja
un Pull Request abierto y espera. En ninguno de los dos casos la máquina cierra el
círculo sola.

## Persistencia

Un registro `PipelineRun` por ejecución, sexto puerto seleccionable por
`AFA_DATABASE_URL` (JSON o PostgreSQL, ADR 0012), con el mismo contrato que los
cinco anteriores: `save_new` exclusivo (un pipeline por ejecución, arbitrado por
`O_EXCL` o la clave primaria), `update` atómico usado fase a fase, y `get`/
`list_all` que descartan un registro ilegible en vez de romper. Un único cuerpo de
tests de contrato se ejecuta contra ambos backends. El informe del revisor se
guarda además como fichero markdown en el directorio de informes, con su ruta
**relativa** persistida (nunca absoluta).

**No se guarda**, a propósito: la descripción de la petición, el prompt, el diff,
rutas absolutas ni la salida cruda de ningún proceso. Sí: los recuentos de
cambios (rutas relativas por invariante), los hallazgos de seguridad ya
redactados, el resultado de cada verificación y el informe del revisor.

## Ningún agente de rol gana capacidades por participar

El pipeline **invoca** a los agentes de rol de seguridad y revisor, que solo leen
su contexto y devuelven datos (ADR 0013): no les inyecta ejecutores, ni git, ni
herramientas de escritura. El guard estructural (`test_role_agents_no_side_effects`)
sigue pasando sin cambios. Quien escribe código es el developer vía el Claude Code
Adapter, que **no** es un agente de rol.

## Alcance y seguridad de red

Este hito no añade ninguna salida de red nueva más allá de las que ya existían
(el developer habla con Anthropic, ADR 0010; la entrega con la forja, ADR 0011).
**Siguen faltando TLS y rate limiting** (ADR 0002): la plataforma debe continuar
escuchando solo en `127.0.0.1`.

## Consecuencias

**A favor**: la fábrica encadena por fin el ciclo completo de `AGENTS.md` en un
solo lanzamiento en segundo plano; cada fase queda persistida y consultable; un
veto de seguridad y un timeout del developer detienen el pipeline con un rastro
claro; con la entrega desactivada no hay ningún efecto externo; y el humano sigue
siendo el único que fusiona.

**En contra**: hay más estado que mantener (un sexto registro y una tabla); el
pipeline reimplementa el pegamento de orquestación en lugar de reutilizar los
casos de uso con bloqueo, a cambio de no reentrar en un bloqueo no reentrante; una
ejecución interrumpida se pierde y hay que replanificar con un `work_request_id`
nuevo; y el contenido de los ficheros nuevos no viaja al agente de seguridad sin
escribir en el índice del workspace (limitación heredada del ADR 0010). Todas son
consecuencias buscadas, no efectos colaterales.
