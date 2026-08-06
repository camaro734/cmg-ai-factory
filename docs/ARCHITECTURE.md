# Arquitectura

## Visión general

```
frontend (Next.js)  ──HTTP──>  backend (FastAPI)  ──>  config/projects.yaml
                                      │
                                      └──> postgres (provisionado, sin usar todavía)
```

## Backend: arquitectura limpia

Cuatro capas. **Las dependencias apuntan siempre hacia dentro**: una capa puede
importar de las interiores, nunca de las exteriores.

```
api  ──>  application  ──>  domain  <──  infrastructure
```

| Capa | Ruta | Responsabilidad | Puede importar |
|---|---|---|---|
| `domain` | `app/domain/` | Entidades, puertos (interfaces) y servicios de dominio. Reglas de negocio puras. | Nada del proyecto |
| `application` | `app/application/` | Casos de uso. Orquesta el dominio a través de puertos. | `domain` |
| `infrastructure` | `app/infrastructure/` | Adaptadores: YAML, LLMs, Git. Implementa los puertos. | `domain` |
| `api` | `app/api/` | Routers HTTP, schemas, inyección de dependencias. | `application`, `domain` |

`app/core/` (configuración, logging, excepciones) es transversal y no contiene
lógica de negocio.

### Por qué

El dominio no sabe si detrás hay OpenAI o Claude, YAML o PostgreSQL. Cambiar de
proveedor de LLM o pasar de YAML a base de datos es escribir un adaptador nuevo,
sin tocar casos de uso ni entidades.

### Invariantes de seguridad codificadas en el dominio

Estas reglas están en las entidades, no en la capa HTTP, para que no se puedan
saltar por otra vía:

- `Project` rechaza `production_access: true` (ver `docs/SECURITY_POLICY.md`).
- `Task` rechaza cualquier rama que no empiece por `ai/` (ver `AGENTS.md`).
- `GitProvider` no expone operaciones de merge ni de despliegue.
- `ExecutionPlan` rechaza un plan de riesgo distinto de `low` sin aprobación
  humana previa, y un plan `blocked` que contenga pasos ejecutables o que no
  indique qué condición permitiría continuar.
- `ExecutionRecord` rechaza convertir en ejecución un plan `blocked`, y repite
  la invariante de aprobación previa del plan.

## Project Manager

`config/projects.yaml` es la **única fuente de verdad** del catálogo de
proyectos. Ningún módulo lo lee directamente: el acceso pasa por el puerto
`ProjectCatalog` (ver [ADR 0006](adr/0006-project-manager.md)). Dos tests
estructurales lo garantizan.

El catálogo describe por proyecto: metadatos, rutas locales, repositorio Git,
rama principal, `toolchain`, `allowed_commands`, `capabilities` y
`preferred_agents`.

**Los comandos son listas de argumentos, nunca cadenas de shell**, y solo se
declaran los verificados en cada repositorio. Quien los ejecuta —y solo los
declarados aquí— es el [Command Runner](#command-runner); el catálogo sigue
siendo la única fuente de verdad sobre qué comando es qué.

`RepositoryInspector` da el estado del repositorio en **solo lectura y sin
red**: `ahead`/`behind` se calculan contra referencias locales ya existentes, y
si faltan se devuelve un warning en lugar de hacer `fetch`.

La API **no expone `local_path`, `workspace_path` ni la URL del repositorio**.

## Workspace Manager

Prepara zonas de trabajo aisladas con **Git worktrees**: un worktree bajo el
`workspace_path` del proyecto, con una rama `ai/*` propia (ver
[ADR 0007](adr/0007-workspace-manager.md)).

Es el primer componente que **escribe**, y escribe poco: `refs/heads/<rama>`,
`.git/worktrees/` y el directorio del workspace. `main`, el árbol de trabajo
principal, el índice y los ficheros versionados quedan intactos.

Todo es **local**: no hay `fetch`, `pull`, `push`, `clone`, `checkout`, `commit`,
`merge`, `rebase`, `reset` ni `clean`. El adaptador tiene su propia lista blanca
—que fija también el sub-subcomando de `worktree`— en lugar de ampliar la del
`RepositoryInspector`, que sigue siendo de solo lectura. Un test registra todos
los comandos git de un ciclo completo y exige que estén en esa lista.

Tampoco ejecuta código, ni tests, ni comandos del catálogo, ni llama a ningún
LLM, ni abre Pull Requests.

**Identificador**: `<proyecto>--<slug>--<sha256 de la rama, 12 hex>`. El hash no
es un secreto: evita que dos ramas con el mismo slug (`ai/feat/x` y `ai/feat-x`)
colisionen en la misma ruta.

**Registro**: un JSON por workspace en `/opt/cmg-ai-factory/state/workspaces/`,
con escritura atómica y permisos 0600. Sin base de datos. Un worktree **sin**
registro de la fábrica se considera no gestionado y **nunca se elimina**; un
registro sin worktree produce un warning de huérfano. En v1 no hay limpieza
automática de ninguno de los dos.

**Eliminación**: `git worktree remove` sin `--force`, jamás `rm -rf`. Se rechaza
con 409 si el workspace tiene cambios o ficheros sin seguimiento. **La rama se
conserva**: borrarla podría perder commits.

La API **no devuelve rutas absolutas**, ni siquiera a `admin`, y `created_by`
sale de la credencial, no del cuerpo de la petición.

## Orchestrator

`POST /api/v1/orchestrator/plan` recibe una descripción en lenguaje natural y
devuelve un `ExecutionPlan`: proyecto, agente, proveedor/modelo recomendados,
nivel de riesgo, pasos propuestos y si requiere aprobación humana previa.

La clasificación vive en `app/domain/services/planning_rules.py` y es
**determinista y local: no interviene ningún LLM** (ver
[ADR 0004](adr/0004-orchestrator-determinista.md)).

El Orchestrator **planifica, no ejecuta**. No crea ramas, no toca repositorios
externos y no llama a ningún proveedor.

### `requires_human_approval`

Significa: *requiere aprobación humana **antes** de que cualquier agente empiece
a ejecutar la tarea*. Es `True` para todo riesgo distinto de `low`.

La aprobación final del Pull Request es una **regla global distinta** y es
obligatoria siempre, también cuando este campo es `False`.

### Riesgos

| Nivel | Significado |
|---|---|
| `low` | Tarea rutinaria sobre código o documentación. |
| `medium` | Ambigua, o toca sistemas sin que aparezca producción. |
| `high` | Menciona producción, despliegue, migraciones, credenciales o datos reales. |
| `blocked` | Destructiva sobre algo sensible, o acceso directo a producción. No se propone ningún paso. |

## Execution Engine

Coordina un plan ya aprobado. **Planifica el Orchestrator, prepara el Workspace
Manager, y este motor lleva la cuenta** (ver [ADR 0008](adr/0008-execution-engine.md)).

En v1 llega hasta preparar un workspace y **ni un paso más**: no ejecuta Claude
Code, ni comandos del catálogo, ni pruebas; no modifica ficheros, no hace commit
ni push, no abre Pull Requests, no habla con GitHub, no llama a ningún LLM y no
toca producción.

**El plan no se confía al cliente.** Como el Orchestrator no persiste planes,
"ejecutar un plan ya creado" significaría reenviarlo, y un plan reenviado se
puede falsificar. El servidor **recalcula siempre** el plan a partir de
`work_request_id`, `description` y `project_hint`; `risk`, `steps` y
`requires_human_approval` no se aceptan del cliente. La `plan_fingerprint`
recibida solo sirve para comprobar que quien llama ejecuta el mismo plan que
vio: si no coincide, 409 y no se crea nada.

**Estados**: `pending_approval`, `ready`, `preparing_workspace`, `prepared`,
`cancelled`, `failed`. Sin aristas de vuelta: reintentar exige un
`work_request_id` nuevo. Un plan `blocked` no llega a ser ejecución (409).

**El workspace se crea solo en `prepare`**, nunca al crear la ejecución. Así,
cancelar antes de preparar significa que no se escribió nada en ningún sitio.
**Cancelar nunca elimina el workspace ni la rama**: se devuelve el
`workspace_id` para que un admin decida.

**Identificador**: `exec--<slug>--<sha256 del work_request_id, 12 hex>`, función
*solo* del `work_request_id` — su unicidad es la defensa contra duplicados.

**Registro**: un JSON por ejecución en `/opt/cmg-ai-factory/state/executions/`,
con escritura atómica, permisos 0600 y creación exclusiva (`O_EXCL`). Sin base
de datos. **No guarda la descripción de la petición ni el texto de los pasos**
—que la incrusta—: solo un digest, el recuento y las **fases** como
`(orden, código estable)`. Los códigos (`prepare_workspace`,
`security_precheck`, `implement_change`, `run_verifications`,
`generate_report`, `open_pull_request`, `human_review`) son un conjunto cerrado:
por construcción no pueden transportar texto libre, rutas ni secretos. Así una
ejecución dice **qué fases tiene** sin acumular lo que escribió el usuario.

Una ejecución interrumpida en `preparing_workspace` no se recupera sola: se
marca con un aviso y decide una persona.

## Command Runner

Ejecuta **solo** comandos declarados en `allowed_commands`, dentro del workspace
de una ejecución en estado `prepared` (ver [ADR 0009](adr/0009-command-runner.md)).

Es el primer componente que **ejecuta código de un proyecto**. Todo su diseño
consiste en acotar qué código, dónde, con qué entorno y durante cuánto tiempo.

**Nada de lo que manda el cliente influye en qué se ejecuta.** El cuerpo de la
petición tiene un solo campo, `run_request_id`. El comando se elige por nombre, y
el nombre pertenece a un conjunto cerrado; el `argv` y el `workdir` salen del
catálogo tal cual. **Nunca hay shell**: `shell=False` explícito y `argv` como
lista, sin ninguna cadena de comando construida en ningún punto.

**Dónde**: la ruta nunca llega desde fuera, se resuelve
`execution_id → ejecución → workspace_id → workspace gestionado`. El repositorio
principal queda descartado por **cinco vías independientes**: contención dentro
de `workspace_path`, exclusión explícita de `local_path`, la entrada de
`git worktree list`, el prefijo `ai/` de la rama, y que sea la rama de esa
ejecución. Están en `domain/services/command_target.py`, no en el caso de uso.

**Estados**: `running`, `succeeded`, `failed`, `timed_out`. Cuatro, todos
alcanzables: sin cola no hay nada esperando y sin ejecución en segundo plano no
hay nada que cancelar. Los tres finales son terminales; relanzar exige un
`run_request_id` nuevo.

**Plazos**: 120 s para `lint` y `typecheck`, 300 s para `test` y `build`. Viven
en el dominio, no en el catálogo. Al vencer se señaliza al **grupo de procesos**
—de ahí `start_new_session=True`—, primero `SIGTERM` y luego `SIGKILL`. La
petición HTTP se mantiene abierta hasta que el comando termina.

**Concurrencia**: un comando por ejecución, con un fichero de bloqueo `O_EXCL`.
Si ya hay uno, 409 sin lanzar nada y sin tocar el bloqueo existente. Se libera
siempre, también ante fallo o plazo vencido. Un bloqueo huérfano no se borra
solo.

**Entorno**: construido desde cero, nunca heredado. Una lista explícita de
variables, fijada por un test. Ni `AFA_API_KEYS`, ni claves de proveedores, ni
`SSH_AUTH_SOCK`. `PATH` se declara en configuración y se valida al arrancar; solo
directorios absolutos.

**Salida**: acotar (32 KiB por extremo, en ficheros temporales) → redactar
(rutas y secretos) → recortar (8 KiB por flujo, cabeza y cola). El orden importa:
recortar primero podría partir un secreto y dejar visible la mitad. `CommandOutput`
rechaza en su constructor lo que supere el límite o contenga rutas absolutas.

**Registro**: un JSON por ejecución de comando en
`/opt/cmg-ai-factory/state/command_runs/`, con las mismas garantías que los
anteriores. Sin base de datos. No guarda rutas, ni variables de entorno, ni el
`argv`, ni la salida completa.

> ⚠️ **No hay aislamiento real de red.** `UV_OFFLINE`, `npm_config_offline` y las
> variables de git reducen el riesgo, pero son ajustes cooperativos: una
> herramienta puede ignorarlos. Los repositorios y comandos ejecutados deben ser
> **de confianza**, la plataforma debe seguir en `127.0.0.1`, y el aislamiento
> mediante contenedores o namespaces es un hito posterior.

`compose_config` **no se ejecuta** en v1, aunque siga declarado en el catálogo:
el socket de Docker equivale a privilegios elevados sobre la máquina. En `erp`,
donde era el único comando, hoy no hay ninguno ejecutable.

## Claude Code Adapter

Lanza Claude Code **dentro del workspace de una ejecución `prepared`**, con un
prompt construido por el servidor y un conjunto cerrado de herramientas (ver
[ADR 0010](adr/0010-claude-code-adapter.md)).

Es el primer componente que **modifica ficheros por cuenta de una IA**. Todo su
diseño consiste en acotar qué agente, dónde, con qué instrucciones, con qué
credencial y durante cuánto tiempo.

**Credencial**: una sesión OAuth preparada **a mano** en
`/opt/cmg-ai-factory/state/agent-home/.claude`. **Ninguna clave viaja por el
entorno ni por `argv`**, y la plataforma no copia nada desde `~/.claude`. Si la
sesión no está preparada, el fallo es seguro: `failed` y un mensaje genérico, sin
rutas ni detalles de la credencial.

**Qué se ejecuta**: `argv` fijo, construido en el dominio.
`--tools Read,Edit,Write,Glob,Grep` fija el conjunto desde la lista blanca, y
`--disallowedTools Bash,WebFetch,WebSearch,…` repite la prohibición desde el otro
lado. **Sin `Bash`**: con él, la contención del workspace dejaría de ser la
frontera real. Nunca `--add-dir` ni `--dangerously-skip-permissions`. Se añaden
`--safe-mode` y `--strict-mcp-config` para dejar la sesión sin `CLAUDE.md`,
skills, plugins, hooks ni servidores MCP.

Los flags se verificaron contra `claude --help` de la versión instalada
(**2.1.215**). `--max-turns` no existe ahí: el límite se expresa con
`--max-budget-usd`.

**El binario** se declara en `AFA_CLAUDE_BINARY_PATH` como ruta absoluta y se
valida al arrancar —existe, es fichero, es ejecutable, y su destino real no cae
en un área donde escriben los agentes—. **No se resuelve por `PATH`.** Sin
declarar, el adaptador queda desactivado y el endpoint responde 409.

**El prompt** lo compone el servidor en `domain/services/agent_prompt.py`: sin
rutas, sin credenciales, sin entorno. Va por **stdin**, nunca en `argv`, que es
legible con `ps`. La descripción del usuario va delimitada y las prohibiciones se
repiten después de ella.

**La descripción se verifica antes de usarse.** El endpoint la acepta —sin la
tarea real el prompt no serviría—, pero el servidor recalcula el plan y exige
tres coincidencias en tiempo constante: el digest de la descripción contra el que
guardó la ejecución, y la huella del plan recalculado contra la almacenada **y**
contra la enviada. Si algo falla: 409, sin proceso y sin registro. Nadie puede
aprobar una tarea inocua y ejecutar otra.

**Dónde**: la ruta nunca llega del cliente. Se reutiliza
`domain/services/command_target.resolve_workdir`, con las **mismas cinco
comprobaciones** del Command Runner, sin reimplementarlas.

**Estados**: `running`, `succeeded`, `failed`, `timed_out`. Los tres finales son
terminales; relanzar exige un `agent_run_request_id` nuevo.

**Plazo**: `AFA_AGENT_TIMEOUT_SECONDS`, por defecto y como máximo **900 s**. Al
vencer se señaliza al grupo de procesos, `SIGTERM` y luego `SIGKILL`.

**Concurrencia: dos bloqueos.** Uno por ejecución —con la misma clave y
directorio que el Command Runner, de modo que un comando y un agente no pueden
trabajar a la vez sobre el mismo workspace— y otro global, para que solo haya un
Claude Code en toda la máquina. Se toman siempre en ese orden.

**Entorno**: construido desde cero. `PATH`, `HOME`, `CLAUDE_CONFIG_DIR`,
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, locale y las cuatro variables de git.
Fuera: `AFA_API_KEYS`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GITHUB_TOKEN` y
`SSH_AUTH_SOCK`. `GIT_SSH_COMMAND=false` hace que un `git push` desde el
workspace falle en lugar de conectarse.

**Cambios**: se registran recuentos y **rutas relativas**, nunca el diff. No hay
`git add` ni `commit`: el workspace queda sucio a propósito y lo revisa una
persona. Los mide `LocalWorkspaceChangeInspector`, un adaptador de **solo
lectura** con su propia lista blanca (`status`, `diff`) — no se amplió la del
`LocalWorkspaceGit`, que además escribe.

**Registro**: un JSON por ejecución de agente en
`/opt/cmg-ai-factory/state/agent_runs/`, con las mismas garantías que los
anteriores. **No guarda la descripción, ni el prompt, ni el `argv`, ni el diff**:
solo `prompt_digest`, `plan_fingerprint` y `prompt_chars`.

**Identificador**: `arun--claude--<sha256 del agent_run_request_id, 12 hex>`.

> ⚠️ **La petición HTTP se mantiene abierta hasta 15 minutos.** Cualquier proxy
> inverso que se ponga por delante necesitará un timeout de lectura **igual o
> mayor que `AFA_AGENT_TIMEOUT_SECONDS`**, o cortará la conexión mientras el
> agente sigue trabajando.

> ⚠️ **Aquí no hay aislamiento de red, y es más grave que en el Command Runner.**
> Claude Code *tiene* que hablar con la API de Anthropic, así que ni siquiera
> caben los ajustes cooperativos que allí reducían el riesgo. La plataforma debe
> seguir en `127.0.0.1`.

**Las verificaciones no se ejecutan con Claude.** Las lanza el Command Runner —a
mano, o automáticamente como parte de la Entrega, justo antes de hacer commit—
y quedan en un registro distinto del de la ejecución de agente.

## Delivery (Entrega)

`POST /api/v1/executions/{id}/delivery` es la fase posterior al agente (ver
ADR 0011): verifica, hace commit, sube la rama `ai/*` y abre un Pull Request
contra la rama principal. Ocurre entera en el servidor y es **síncrona**: la
respuesta ya incluye el desenlace de las cuatro fases.

Solo se ejecuta si una ejecución de agente terminó `succeeded` y dejó cambios,
y solo abre el Pull Request si el riesgo del plan (medium/high/blocked) ya tiene
aprobación humana. Nunca fusiona el Pull Request ni hace `push` a la rama
principal.

### Verificar antes de entregar

La primera fase, **`verify`**, ejecuta las verificaciones automáticas que
`config/projects.yaml` declara para el proyecto —los mismos comandos y las
mismas garantías que el [Command Runner](#command-runner) (ADR 0009)—:

- **Solo comandos ya autorizados.** `domain/services/verification_rules.py`
  elige, de un conjunto cerrado (`lint`, `typecheck`, `test`, `build`), los que
  el proyecto declara en `allowed_commands`, que no estén bloqueados
  (`compose_config` nunca corre) y para los que declare la capacidad que exijan
  (`test` exige `run_tests`). No hay comando libre, ni argumentos añadidos, ni
  uno inventado para la ocasión.
- **Sin red propia y sin shell.** La fase reutiliza el mismo `CommandExecutor`,
  el mismo `command_policy` y el mismo `command_target` que el Command Runner:
  `shell=False`, entorno mínimo construido desde cero, y las cinco
  comprobaciones que descartan el repositorio principal.
- **Bloquea la entrega entera.** Si algún comando falla o vence su plazo, la
  fase `verify` termina en `FAILED` y las tres fases siguientes (`commit`,
  `push`, `pull_request`) se marcan `SKIPPED`: no se escribe nada en git ni se
  abre ningún Pull Request.
- **Un proyecto sin comandos de verificación declarados** (como `erp`) no
  bloquea nunca por esta fase: no hay nada que comprobar, así que `verify`
  termina en `SUCCEEDED` con un detalle que lo dice.

No se reutiliza el caso de uso `RunCommand` para ejecutar cada verificación: la
Entrega ya sostiene el bloqueo por ejecución cuando llega a esta fase, y
`RunCommand` intentaría tomarlo de nuevo. En su lugar, la fase de verificación
llama directamente al mismo `CommandExecutor`, con las mismas comprobaciones de
política y de destino aplicadas a mano.

### Qué no guarda el registro

Igual que el resto de la plataforma: ni la descripción de la tarea, ni rutas
absolutas, ni el `stderr` de git, ni el diff. El mensaje de commit y el cuerpo
del Pull Request se construyen de forma determinista
(`domain/services/delivery_rules.py`), sin una palabra escrita por quien pidió
la tarea.

## Estado actual

Implementado:

- `GET /health` (público) y `GET /api/v1/status` (autenticado)
- Project Manager: catálogo, detalle, estado Git de solo lectura y comandos
- `POST /api/v1/orchestrator/plan` (planificación determinista, sin LLM)
- Workspace Manager: crear, listar, consultar y eliminar worktrees `ai/*`
- Execution Engine: registrar, aprobar, preparar y cancelar ejecuciones (sin LLM)
- Command Runner: ejecutar comandos del catálogo en un workspace preparado
- Claude Code Adapter: lanzar un agente en un workspace preparado y registrar
  qué cambió (requiere `AFA_CLAUDE_BINARY_PATH` y una sesión preparada a mano)
- Delivery: verificar (con los comandos ya autorizados del catálogo), commit,
  push y Pull Request tras un agente que terminó bien (requiere
  `AFA_DELIVERY_ENABLED` y las credenciales de GitHub preparadas a mano)
- Autenticación por API key y autorización por rol
- Validación de configuración en el arranque
- Logging estructurado (JSON fuera de desarrollo)

Y sobre esa base, lo llegado con los ADRs 0012–0021 (este documento describe el
núcleo; el detalle vive en cada ADR):

- **Persistencia opcional en PostgreSQL** (ADR 0012): con `AFA_DATABASE_URL`,
  ocho registros pasan a base de datos; `command_runs`, `deliveries`,
  `pr_reviews` y el cofre de credenciales siguen siempre en ficheros. El
  esquema se gestiona con Alembic — tras cambiar de rama a mano, comprobar
  `alembic current` vs `alembic heads` antes de reiniciar.
- **Proveedores de LLM reales** (OpenAI, Anthropic, Gemini, Kimi) con claves
  gestionadas desde el panel, cifradas con AES-GCM y resolución perezosa; el
  stub queda solo como fallback ruidoso sin credencial.
- **Agentes de rol sobre LLM** (ADR 0013) y **pipeline del ciclo completo**
  (ADR 0014) con bucle de corrección (ADR 0015), gobernanza de bloqueos
  (ADR 0016), aprobación de un clic y autodespliegue (ADR 0017).
- **Plantilla de equipo editable** desde el panel (ADR 0018), con las
  reasignaciones persistidas fuera del árbol desplegable (ADR 0021).
- Roles **Diseñador** (ADR 0019) e **Investigador** (ADR 0020) con sus fases
  aprobables.

Sin implementar: la persistencia de tareas (`TaskRepository`) del scaffold
original quedó superada por el modelo de ejecuciones y pipelines.

## Autenticación y autorización

API key en la cabecera `X-API-Key`. Las identidades se declaran en
`AFA_API_KEYS` (JSON) y se validan al construir la aplicación: sin claves
válidas el proceso no arranca. Ver
[ADR 0005](adr/0005-autenticacion-api-keys.md).

**Protegido por defecto**: la dependencia `require_principal` se declara en el
router de `/api/v1`, de modo que un endpoint nuevo nace cerrado. Para dejarlo
público hay que sacarlo de ese router, y eso se ve en el diff.

| Endpoint | Acceso |
|---|---|
| `GET /health` | público, solo `{"status":"ok"}` |
| `GET /api/v1/status` | autenticado, cualquier rol |
| `GET /api/v1/projects` | `read:projects` |
| `GET /api/v1/projects/{key}` | `read:projects` |
| `GET /api/v1/projects/{key}/status` | `read:project_status` |
| `GET /api/v1/projects/{key}/commands` | `read:project_commands` |
| `POST /api/v1/orchestrator/plan` | `create:plan` |
| `POST /api/v1/workspaces` | `create:workspace` |
| `GET /api/v1/workspaces` | `read:workspaces` |
| `GET /api/v1/workspaces/{id}` | `read:workspaces` |
| `DELETE /api/v1/workspaces/{id}` | `delete:workspace` |
| `POST /api/v1/executions` | `create:execution` |
| `GET /api/v1/executions` | `read:executions` |
| `GET /api/v1/executions/{id}` | `read:executions` |
| `POST /api/v1/executions/{id}/approve` | `approve:execution` |
| `POST /api/v1/executions/{id}/prepare` | `prepare:execution` |
| `POST /api/v1/executions/{id}/cancel` | `cancel:execution` |
| `POST /api/v1/executions/{id}/commands/{name}` | `run:command` |
| `GET /api/v1/command-runs` | `read:command_runs` |
| `GET /api/v1/command-runs/{run_id}` | `read:command_runs` |
| `POST /api/v1/executions/{id}/agents/claude` | `run:agent` |
| `GET /api/v1/agent-runs` | `read:agent_runs` |
| `GET /api/v1/agent-runs/{agent_run_id}` | `read:agent_runs` |
| `POST /api/v1/executions/{id}/delivery` | `run:delivery` |

| Rol | `read:projects` | `read:project_status` | `read:project_commands` | `create:plan` |
|---|---|---|---|---|
| `viewer` | ✅ | ❌ | ❌ | ❌ |
| `operator` | ✅ | ✅ | ❌ | ✅ |
| `admin` | ✅ | ✅ | ✅ | ✅ |

| Rol | `read:workspaces` | `create:workspace` | `delete:workspace` |
|---|---|---|---|
| `viewer` | ❌ | ❌ | ❌ |
| `operator` | ✅ | ❌ | ❌ |
| `admin` | ✅ | ✅ | ✅ |

| Rol | `read:executions` | `create:execution` | `approve:execution` | `prepare:execution` | `cancel:execution` |
|---|---|---|---|---|---|
| `viewer` | ❌ | ❌ | ❌ | ❌ | ❌ |
| `operator` | ✅ | ❌ | ❌ | ❌ | ❌ |
| `admin` | ✅ | ✅ | ✅ | ✅ | ✅ |

| Rol | `read:command_runs` | `run:command` |
|---|---|---|
| `viewer` | ❌ | ❌ |
| `operator` | ✅ | ❌ |
| `admin` | ✅ | ✅ |

| Rol | `read:agent_runs` | `run:agent` |
|---|---|---|
| `viewer` | ❌ | ❌ |
| `operator` | ✅ | ❌ |
| `admin` | ✅ | ✅ |

| Rol | `run:delivery` |
|---|---|
| `viewer` | ❌ |
| `operator` | ❌ |
| `admin` | ✅ |

Lanzar un comando **ejecuta código de un proyecto**; leer el resultado no ejecuta
nada. Son dos actos distintos, y por eso son dos permisos. Ver
[ADR 0009](adr/0009-command-runner.md).

Lo mismo con el agente, y por una razón más fuerte: lanzarlo **modifica ficheros
del proyecto**. Ver [ADR 0010](adr/0010-claude-code-adapter.md).

Entregar **escribe en el historial de git y en la forja**: commit, push y Pull
Request. Reservado por completo a `admin`, sin permiso de solo lectura
separado — la respuesta de la entrega ya incluye el desenlace de cada fase, así
que no hace falta un segundo endpoint para consultarlo. Ver ADR 0011.

Crear y eliminar workspaces **escribe en un repositorio**: por eso se reservan a
`admin`. Ver [ADR 0007](adr/0007-workspace-manager.md).

Las cinco acciones sobre ejecuciones tienen **un permiso cada una**, no uno
compartido: preparar escribe en un repositorio, aprobar levanta un control de
seguridad y cancelar cierra una ejecución. Ver
[ADR 0008](adr/0008-execution-engine.md).

Respuestas: sin credencial o con credencial desconocida, **401 idéntico**;
autenticado sin permiso, **403**. Los logs registran `principal_id`, rol, ruta y
resultado — nunca la clave, ni fragmentos, ni hashes.

> ⚠️ La plataforma escucha solo en `127.0.0.1`; en producción hay nginx con TLS
> y basic auth por delante. **Sigue faltando rate limiting** y autenticación por
> usuario en el panel. Ver `docs/adr/0002-autenticacion-diferida.md`.
