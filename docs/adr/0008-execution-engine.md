# ADR 0008 — Execution Engine v1

- Estado: aceptada
- Fecha: 2026-07-19

## Contexto

El [ADR 0004](0004-orchestrator-determinista.md) dejó un Orchestrator que
planifica y no ejecuta. El [ADR 0007](0007-workspace-manager.md) dejó un
Workspace Manager que prepara zonas de trabajo aisladas. Entre ambos falta la
pieza que **coordina**: recibir un plan aprobado, comprobar que puede seguir
adelante, preparar el sitio donde se trabajará y llevar la cuenta del estado.

Esa pieza es la que, más adelante, lanzará agentes. Precisamente por eso esta
primera versión llega hasta **preparar**, y ni un paso más.

## Decisión

Un Execution Engine que registra, aprueba, prepara y cancela ejecuciones.

| Operación | Endpoint | Permiso |
|---|---|---|
| Crear | `POST /api/v1/executions` | `create:execution` |
| Listar | `GET /api/v1/executions` | `read:executions` |
| Consultar | `GET /api/v1/executions/{id}` | `read:executions` |
| Aprobar | `POST /api/v1/executions/{id}/approve` | `approve:execution` |
| Preparar | `POST /api/v1/executions/{id}/prepare` | `prepare:execution` |
| Cancelar | `POST /api/v1/executions/{id}/cancel` | `cancel:execution` |

Fuera de alcance en v1, sin excepción: ejecutar Claude Code, llamar a cualquier
LLM, ejecutar comandos del catálogo o pruebas, modificar ficheros del proyecto,
commits, push, Pull Requests, GitHub, producción, y workers o colas.

## El problema de fondo: un plan no se puede confiar al cliente

`POST /api/v1/orchestrator/plan` **no persiste nada**. Devuelve el plan y lo
olvida. Así que "ejecutar un plan ya creado" solo puede significar que el
cliente lo reenvía — y un plan reenviado es un plan que se puede falsificar.
Bastaría con mandar `risk: "low"` y `requires_human_approval: false` para
saltarse justo los controles del ADR 0004.

### Decisión: el servidor recalcula, siempre

El cliente envía únicamente lo que describe la petición:

```
work_request_id, description, project_hint, plan_fingerprint
```

El servidor **recalcula el plan** con las mismas reglas deterministas, y compara
su huella con la recibida. `risk`, `steps`, `requires_human_approval` y el
proyecto resuelto **no se aceptan del cliente en ningún caso**.

Esto es posible porque el ADR 0004 garantiza determinismo: la misma petición da
siempre el mismo plan. La huella no autoriza nada — solo verifica que el cliente
está ejecutando **el mismo plan que vio**. Si no coincide:

- **409**,
- no se crea registro,
- no se crea workspace,
- no se dice cuál era la huella correcta.

La receta de la huella es sha256 sobre `work_request_id`, proyecto, agente,
proveedor, modelo, riesgo, `requires_human_approval`, número de pasos, cada paso
como `orden:descripción`, y la condición de desbloqueo. Está fijada en
`execution_rules.plan_fingerprint`: **cambiarla invalida las huellas de los
clientes**, así que es un cambio con versión, no un retoque.

Es la misma restricción que el ADR 0004 impone a un futuro LLM, aplicada también
al cliente HTTP: se puede subir el riesgo, nunca bajarlo.

Se descartó la alternativa de persistir los planes en el Orchestrator. Es más
limpia a largo plazo y probablemente sea el siguiente paso, pero obliga a tocar
el Orchestrator y a mantener un registro más. El recálculo da la misma garantía
sin ampliar la superficie.

## Identificador

```
exec--<slug legible>--<sha256 del work_request_id, 12 hex>
exec--req-1--9456bdfa12ea
```

**Función solo del `work_request_id`**, deliberadamente. Incluir el proyecto
—como hace el identificador de workspace— habría permitido que dos peticiones
con el mismo `work_request_id` y descripciones que resolvieran a proyectos
distintos generaran dos ejecuciones. **La unicidad del identificador es la
defensa contra duplicados**, así que no puede depender de nada más.

Sin puntos ni barras: llega por URL y da nombre a un fichero del registro.

## Estados

```
                    plan blocked ──> ✗ 409, no se crea ejecución

  crear ──> pending_approval ──approve──> ready ──prepare──> preparing_workspace
                    │                       │                    │
                  cancel                  cancel           ┌─────┴─────┐
                    │                       │              ▼           ▼
                    ▼                       ▼           prepared    failed
                cancelled  <────────────────┴──────────────┘
```

| Desde | Hacia |
|---|---|
| — | `pending_approval` si el plan exige aprobación; `ready` si no |
| `pending_approval` | `ready` (aprobación), `cancelled` |
| `ready` | `preparing_workspace`, `cancelled` |
| `preparing_workspace` | `prepared`, `failed` |
| `prepared` | `cancelled` |
| `cancelled`, `failed` | — |

`prepared` es terminal en v1 porque lo siguiente sería ejecutar, y ejecutar está
fuera de alcance.

**Sin aristas de vuelta.** `failed` no regresa a `ready`, y `cancelled` no
regresa a nada. Reintentar exige un `work_request_id` nuevo y un plan nuevo, de
modo que un reintento sea siempre una decisión explícita y quede registrado
aparte. Un motor que se reintenta solo es un motor que hace las cosas dos veces.

La tabla vive en `execution_rules.ALLOWED_TRANSITIONS` y un test recorre las
**36 combinaciones** de estados exigiendo que solo las siete declaradas pasen.

### Un plan bloqueado no llega a ser una ejecución

Se rechaza con 409 e incluye la condición de desbloqueo —que escribimos
nosotros en las reglas de planificación, así que es segura de mostrar. No existe
un estado `blocked` en el motor: sería una ejecución que existe y no puede
avanzar nunca.

## Cuándo se crea el workspace

**Nunca al crear la ejecución.** Solo en `POST /{id}/prepare`, y solo desde
`ready`. Tres razones:

1. Registrar la intención no debe escribir en ningún repositorio.
2. `cancelled` antes de `prepare` significa literalmente *no se escribió nada en
   ningún sitio*.
3. Un plan que requiere aprobación no puede crear una rama por accidente: no se
   sale de `pending_approval` sin que un admin apruebe.

El workspace lo crea `CreateWorkspace`, con sus nueve validaciones y su lista
blanca de git (ADR 0007). El motor no reimplementa nada de eso. La rama se
deriva del `work_request_id`: `ai/task/<slug>-<hash>`, determinista y `ai/*` por
construcción.

Si la creación falla, la ejecución queda en `failed` y se responde 409 con un
mensaje nuestro. Solo se propaga el texto de los errores que redactamos a mano
(`ConflictError`, `DomainValidationError`); cualquier otro se sustituye por un
genérico, porque el stderr de git puede contener rutas.

## Registro sin base de datos

Un JSON por ejecución en `/opt/cmg-ai-factory/state/executions/<id>.json`, con
las mismas garantías que el registro de workspaces: escritura atómica, `0700` el
directorio, `0600` los ficheros, marca `managed_by`, y los registros ilegibles o
ajenos se omiten en lugar de romper el listado.

Y una garantía propia: **`save_new` abre con `O_CREAT | O_EXCL`**. Arbitra el
sistema de ficheros, no una comprobación previa que otra petición pueda
adelantar. Esto cierra la carrera que el ADR 0007 dejó abierta para workspaces.

### Qué no se guarda

- **La descripción de la petición.** Solo su digest, para poder correlacionar.
- **El texto de los pasos**, que incrusta esa descripción.
- **Rutas absolutas.** La ruta del workspace vive en su propio registro.

### Qué sí se guarda de los pasos: fases con código estable

Una ejecución sin nada de sus pasos sería opaca. Así que cada paso se guarda
como `(orden, código)`, donde el código es un valor de `PlanStepKind`:

```
prepare_workspace   security_precheck   implement_change
run_verifications   generate_report     open_pull_request   human_review
```

La garantía es estructural, no una comprobación: **`PlanStepKind` es un conjunto
cerrado**, así que un código no puede transportar texto libre, rutas, secretos ni
contenido de ficheros. `execution_rules.safe_steps` es el único camino de un paso
a una ejecución, y ahí es donde se tira el texto.

Los valores son **contrato**: se leen desde registros ya escritos, así que se
añaden códigos nuevos pero no se renombran los existentes. Un código desconocido
al releer invalida el registro entero, en lugar de devolverlo a medias.

`step_count` se mantiene junto a las fases, y una invariante de `ExecutionRecord`
exige que coincidan: si pudieran discrepar, no habría forma de saber cuál miente.

El texto legible sigue existiendo en el plan que devuelve el Orchestrator —donde
`PlanStep` lleva `description` **y** `kind`—, en manos de quien lo pidió. Lo que
no ocurre es que la plataforma lo acumule en disco.

Consecuencia asumida: una ejecución dice **qué fases tiene**, no en qué consistía
la tarea. Es el compromiso buscado.

## Duplicados

Tres capas: identificador determinista, comprobación previa con 409 claro, y
`save_new` exclusivo como garantía real. Una ejecución `cancelled` o `failed`
**no se reutiliza**.

## Proceso interrumpido

Una caída durante `preparing_workspace` deja la ejecución en ese estado. Sin
colas ni workers no hay forma honesta de recuperarla automáticamente, así que
**no se recupera, no se modifica y no se borra nada**: pasados 15 minutos, las
consultas añaden un aviso auditable y decide una persona. Mismo criterio que los
registros huérfanos del ADR 0007.

## Permisos

| Rol | `read` | `create` | `approve` | `prepare` | `cancel` |
|---|---|---|---|---|---|
| `viewer` | ❌ | ❌ | ❌ | ❌ | ❌ |
| `operator` | ✅ | ❌ | ❌ | ❌ | ❌ |
| `admin` | ✅ | ✅ | ✅ | ✅ | ✅ |

Cinco permisos separados, no uno reutilizado. Preparar un workspace escribe en
un repositorio; aprobar levanta un control de seguridad; cancelar cierra una
ejecución. Son actos distintos, y con permisos distintos se puede retirar uno
sin retirar los demás.

`approved_by`, `created_by`, `cancelled_by` y `prepared_by` salen **siempre** de
la credencial autenticada, nunca del cuerpo de la petición.

El permiso se comprueba antes de mirar si la ejecución existe: un rol sin
permiso recibe 403 y no puede sondear qué ejecuciones hay.

## Alcance fijado por tests

`tests/test_execution_no_side_effects.py` comprueba que ningún módulo del motor
importa `subprocess`, `httpx`, `requests`, `urllib`, `socket`, `anthropic`,
`openai`, `github`, `llm_provider` ni `git_provider`, y que la lista de módulos
del motor está completa —un fichero nuevo sin revisar rompe la suite—. Además,
un test sabotea `subprocess.run` entero y comprueba que crear y cancelar no
lanzan **ni un solo proceso**, y otro verifica que preparar deja el repositorio
principal idéntico byte a byte, en su rama y limpio.

Es deliberado que estos tests fallen aunque el código funcione: comprueban
alcance, no comportamiento.

## Seguridad de red: el ADR 0002 sigue abierto

Este hito no añade ninguna salida a la red, pero **siguen faltando TLS y rate
limiting**. La plataforma debe continuar escuchando solo en `127.0.0.1`.

## Consecuencias

**A favor**: el riesgo de un plan ya no depende de lo que declare el cliente;
cancelar antes de preparar es una garantía verificable de que no se escribió
nada; los estados terminales impiden reintentos silenciosos; y sigue sin haber
base de datos.

**En contra**: hay más estado en disco fuera de Git; un `work_request_id`
quemado por un fallo obliga a replanificar; el registro no dice en qué consistía
la tarea; y una ejecución colgada en `preparing_workspace` requiere intervención
manual. Las cuatro son consecuencias buscadas, no efectos colaterales.
