# ADR 0010 — Claude Code Adapter v1

- Estado: aceptada
- Fecha: 2026-07-19

## Contexto

El [ADR 0007](0007-workspace-manager.md) dejó zonas de trabajo aisladas. El
[ADR 0008](0008-execution-engine.md) dejó ejecuciones que llegan hasta
`prepared`. El [ADR 0009](0009-command-runner.md) dejó la primera pieza que
ejecuta código de un proyecto, y dijo explícitamente que Claude Code quedaba
fuera de alcance.

Falta la pieza que **pone un agente a trabajar**. Es la primera de la plataforma
que modifica ficheros por cuenta de una IA, así que todo su diseño consiste en
acotar qué agente, dónde, con qué instrucciones, con qué credencial y durante
cuánto tiempo.

## Decisión

Un Claude Code Adapter que lanza el binario de Claude Code **dentro del
workspace de una ejecución en estado `prepared`**, con un prompt construido por
el servidor y un conjunto cerrado de herramientas.

| Operación | Endpoint | Permiso |
|---|---|---|
| Lanzar | `POST /api/v1/executions/{execution_id}/agents/claude` | `run:agent` |
| Listar | `GET /api/v1/agent-runs` | `read:agent_runs` |
| Consultar | `GET /api/v1/agent-runs/{agent_run_id}` | `read:agent_runs` |

Fuera de alcance en v1, sin excepción: commits, push, Pull Requests, GitHub API,
`Bash` dentro de Claude, ejecutar pruebas desde Claude, varios agentes en
paralelo, otros proveedores de LLM, producción y ejecución fuera del workspace.

**Las verificaciones se ejecutan después con el Command Runner, no con Claude.**
Son dos actos distintos y quedan en dos registros distintos.

## Autenticación: sesión OAuth, ninguna clave en el entorno

Claude Code necesita credencial. Pasarla por variable de entorno la pondría al
alcance de cualquier cosa que imprimiera el entorno del proceso hijo, así que
**no se pasa ninguna**.

En su lugar hay un `CLAUDE_CONFIG_DIR` propio de la fábrica:

```
/opt/cmg-ai-factory/state/agent-home/.claude
```

La sesión se prepara **a mano, una vez, después del merge**, y vive ahí con
permisos restrictivos. La plataforma **no copia nada desde `~/.claude`**: un
adaptador que copiara credenciales del usuario sería exactamente el
comportamiento que este ADR existe para evitar.

`HOME` apunta también a ese directorio, no al del usuario `aifactory`: ahí viven
`~/.ssh` y `~/.config`, y ningún agente tiene por qué poder leerlos.

Se descartó `--bare`. Aísla mejor —salta hooks, plugins, `CLAUDE.md` y
keychain—, pero su documentación es explícita en que la autenticación pasa a ser
**estrictamente `ANTHROPIC_API_KEY` o `apiKeyHelper`**, es decir, obliga a
exactamente el secreto en el entorno que queríamos eliminar. Se usa `--safe-mode`,
que desactiva las mismas personalizaciones sin tocar la autenticación.

**Si Claude no está autenticado, el fallo es seguro**: el proceso termina con
error, el `AgentRun` queda en `failed` y hacia fuera va un mensaje genérico. No
se dicen rutas, ni el estado de la credencial, ni qué falta configurar.

## Qué se ejecuta: `argv` fijo, verificado contra el binario instalado

El `argv` se construye en el dominio y **no admite nada del cliente**:

```
--print                        no interactivo
--output-format json           salida estructurada
--model <del catálogo>         preferred_agents, nunca de la petición
--permission-mode acceptEdits  edita ficheros, no ejecuta nada
--tools Read,Edit,Write,Glob,Grep
--disallowedTools Bash,WebFetch,WebSearch,NotebookEdit,Task
--strict-mcp-config            sin --mcp-config ⇒ ningún servidor MCP
--safe-mode                    sin CLAUDE.md, skills, plugins, hooks ni MCP
--disable-slash-commands
--no-session-persistence
--max-budget-usd <configurable>
```

`--tools` fija el conjunto **desde la lista blanca**: lo que no está, no existe
para esa sesión. `--disallowedTools` repite la prohibición desde el otro lado. La
redundancia es deliberada, igual que las cinco comprobaciones de ruta del
ADR 0009: la que falle no debe ser la única.

**Sin `Bash`.** Con `Bash`, las comprobaciones de contención dejarían de ser la
frontera real: un `cd` y un `git push` estarían a una llamada de distancia. Es la
prohibición que más capacidad quita al agente, y la que más protege.

**Nunca `--add-dir`**, que es justo el flag que ampliaría el alcance de ficheros
más allá del workspace, y **nunca `--dangerously-skip-permissions`** ni
`--allow-dangerously-skip-permissions`. Un test comprueba que no aparecen en
ningún módulo del slice.

### Los flags se verificaron contra el binario instalado

Se comprobó `claude --help` en la versión **2.1.215** antes de escribir el
`argv`. Un hallazgo concreto: **`--max-turns` no existe** en esta versión, así
que el límite de trabajo se expresa con `--max-budget-usd`. No se usa ningún
flag que no aparezca en esa ayuda.

Consecuencia asumida: el `argv` está acoplado a una familia de versiones de
Claude Code. Una actualización mayor puede requerir revisarlo, y es preferible a
inventar opciones que fallarían en tiempo de ejecución.

## El binario: ruta absoluta configurada, nunca el PATH

`AFA_CLAUDE_BINARY_PATH` se declara en configuración y se **valida al arrancar**:
absoluta, existe, es un fichero, es ejecutable, y su destino real —resueltos los
enlaces simbólicos— sigue fuera de los directorios donde escriben los agentes.

No se resuelve `claude` por `PATH`. Un `PATH` lo bastante ancho para encontrar el
binario es un `PATH` en el que alguien puede colocar otro, y la resolución
ocurriría en tiempo de ejecución en lugar de al arrancar.

## El prompt: construido por el servidor, entregado por stdin

El prompt lo compone `domain/services/agent_prompt.py`, función pura, a partir
de: instrucciones fijas de seguridad, la descripción **verificada** de la tarea,
`project_key`, la rama del workspace y las fases del plan como códigos de
`PlanStepKind`.

Se entrega por **stdin**, nunca en `argv`: lo que va en `argv` es visible en
`ps` para cualquier proceso de la máquina.

No contiene credenciales, ni rutas absolutas, ni contenido de variables de
entorno, ni instrucciones traídas de ficheros de fuera del workspace.

### La descripción se verifica antes de usarse

El endpoint vuelve a aceptar `description`, `project_hint` y `plan_fingerprint`,
porque sin la tarea real el prompt no sirve para nada. Pero **no se confía**: se
aplica la misma doctrina del ADR 0008, con una comprobación más.

1. El servidor **recalcula el plan** con las reglas deterministas, usando el
   `work_request_id` de la ejecución y la `description` recibida.
2. El digest de la descripción debe coincidir con el `description_digest` que la
   ejecución guardó al crearse.
3. La huella del plan recalculado debe coincidir con la `plan_fingerprint`
   almacenada en la ejecución **y** con la que envía el cliente.

Las tres comparaciones son en tiempo constante. Si alguna falla: **409**, no se
lanza ningún proceso y no se crea ningún registro. El efecto buscado es que la
descripción usada para construir el prompt sea, demostrablemente, la misma que
originó la ejecución: nadie puede aprobar una tarea inocua y ejecutar otra.

### Qué se guarda de la descripción: nada

Ni el texto, ni el prompt completo. Solo `prompt_digest`, `plan_fingerprint` y
`prompt_chars`. La descripción no aparece en logs, ni en respuestas, ni en el
registro JSON, ni en `argv`.

Límites de forma: entre 1 y 8.000 caracteres, sin bytes nulos, y con los saltos
de línea normalizados a `\n` antes de nada. Un texto de 8 KiB es de sobra para
describir una tarea y acota lo que puede entrar en el prompt.

## Dónde: las mismas cinco comprobaciones, reutilizadas

La ruta **nunca llega desde el cliente**:

```
execution_id → ejecución (prepared) → workspace_id → workspace gestionado → ruta
```

Sobre esa ruta se aplica `domain/services/command_target.resolve_workdir`, el
mismo del ADR 0009, sin reimplementar nada: contención en `workspace_path`,
exclusión de `local_path`, entrada de `git worktree list` no principal, rama
`ai/`, y que sea la rama de esta ejecución. Un workspace sin registro de la
fábrica no se toca.

## Estados

```
  lanzar ──> running ──┬──> succeeded   (código de salida 0)
                       ├──> failed      (cualquier otro desenlace)
                       └──> timed_out   (interrumpido por plazo)
```

Cuatro, todos alcanzables, y los tres finales terminales. Mismo criterio y misma
justificación que el ADR 0009: sin cola no hay `pending`, y sin ejecución en
segundo plano no hay `cancelled`. Un `timed_out` **no guarda código de salida**.

## Plazos

Configurable en `AFA_AGENT_TIMEOUT_SECONDS`, por defecto **900 s**, y con **900 s
como máximo**: un valor mayor se rechaza al arrancar. El plazo vive en la
configuración validada, no en el catálogo.

Vencido el plazo se señaliza al **grupo de procesos** —`start_new_session=True`—,
primero `SIGTERM`, cinco segundos de margen, luego `SIGKILL`. Sin eso sobrevivirían
los procesos que Claude Code lanza por debajo.

> ⚠️ **La petición HTTP se mantiene abierta hasta 15 minutos.** Es más que los
> cinco del Command Runner. Cualquier proxy inverso que se ponga por delante
> —nginx, Traefik, un balanceador— necesitará un timeout de lectura **igual o
> mayor que `AFA_AGENT_TIMEOUT_SECONDS`**, o cortará la conexión mientras el
> agente sigue trabajando. La alternativa —ejecución en segundo plano y sondeo—
> exige la infraestructura que el ADR 0003 descartó.

## Concurrencia: dos bloqueos

1. **Por ejecución**, con la misma clave y el mismo directorio que el Command
   Runner. Así un comando del catálogo y Claude **no pueden trabajar a la vez
   sobre el mismo workspace**, que es donde de verdad se pisarían.
2. **Global**, con una clave fija, para que solo haya un Claude Code corriendo en
   toda la máquina.

Ambos con `O_CREAT | O_EXCL`, liberados en `finally`, y **sin borrado automático
de huérfanos**: un PID se reutiliza, y borrar el bloqueo de un agente que sigue
vivo es el fallo que el bloqueo existe para evitar. Decide una persona.

El global se toma **después** del de ejecución y se libera antes, en orden
inverso: tomarlos siempre en el mismo orden es lo que impide un interbloqueo.

## Entorno: construido desde cero

Se parte de un diccionario vacío. La lista completa, fijada por un test:

```
PATH  HOME  CLAUDE_CONFIG_DIR  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC
LANG  LC_ALL  TZ  CI  NO_COLOR  TERM
GIT_TERMINAL_PROMPT=0  GIT_ASKPASS=  GIT_SSH_COMMAND=false  GIT_OPTIONAL_LOCKS=0
```

Explícitamente **fuera**: `AFA_API_KEYS`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
`GITHUB_TOKEN`, `SSH_AUTH_SOCK` y todo lo demás del proceso servidor. Un test
compara el diccionario completo con esta lista y comprueba, uno a uno, que esos
nombres no están.

`GIT_SSH_COMMAND=false` importa aquí más que en el Command Runner: es lo que hace
que un `git push` desde dentro del workspace **falle en lugar de conectarse**,
incluso si algo lograra invocarlo.

## Cambios: se miden, no se recogen

Terminado el agente se registra un resumen del trabajo: ficheros modificados,
creados y borrados, líneas añadidas y quitadas, y las **rutas relativas**. El
ADR 0009 ya estableció que una ruta relativa es segura y es la parte útil.

**No se guarda el diff.** No se ejecuta `git add`, ni `git commit`, ni nada que
escriba en el índice. El workspace queda sucio a propósito: ese es el entregable,
y lo revisa una persona.

### Un inspector nuevo, no una lista blanca más ancha

Medir los cambios necesita `git diff --numstat`, y la lista blanca del
`LocalWorkspaceGit` **no** incluye `diff` —hay un test que la fija exactamente en
`{worktree, rev-parse, status, branch}`—. Ampliarla daría capacidad nueva a un
adaptador que además escribe.

Así que se añade `LocalWorkspaceChangeInspector`: adaptador propio, **de solo
lectura**, con su lista blanca de dos formas (`status`, `diff`) y el mismo
entorno blindado. Es el mismo razonamiento con el que el ADR 0007 decidió no
ampliar el `LocalRepositoryInspector`.

Limitación asumida: `git diff --numstat` no cuenta las líneas de un fichero **sin
seguimiento**, y contarlas exigiría un `git add`, que está prohibido. Los
ficheros nuevos aparecen en el recuento de creados, con sus rutas, pero sus
líneas no suman. Es preferible a escribir en el índice del workspace.

## Registro sin base de datos

Un JSON por ejecución de agente en `/opt/cmg-ai-factory/state/agent_runs/`, con
las mismas garantías que los tres registros anteriores: `0700` el directorio,
`0600` los ficheros, escritura atómica, `save_new` con `O_CREAT | O_EXCL`, marca
`managed_by`, y los registros ilegibles o ajenos se omiten en lugar de romper el
listado.

**No se guarda**: la descripción, el prompt, el `argv`, las variables de entorno,
rutas absolutas ni la salida completa.

El estado se persiste **antes** de lanzar el proceso: si el servidor cae a mitad,
queda el rastro en `running`.

## Identificador

```
arun--claude--<sha256 del agent_run_request_id, 12 hex>
arun--claude--7d1e44b90c2a
```

Función **solo** del `agent_run_request_id`, obligatorio y aportado por quien
llama. La unicidad la arbitra el sistema de ficheros con `O_EXCL`, y **relanzar
exige un identificador nuevo**: un resultado anterior no se sobrescribe jamás.
Misma regla de reintentos que los ADR 0008 y 0009.

Sin puntos ni barras: llega por URL y da nombre a un fichero.

## Permisos

| Rol | `read:agent_runs` | `run:agent` |
|---|---|---|
| `viewer` | ❌ | ❌ |
| `operator` | ✅ | ❌ |
| `admin` | ✅ | ✅ |

Dos permisos, no uno. Lanzar un agente modifica ficheros; leer el resultado no
modifica nada. `requested_by` sale **siempre** de la credencial autenticada. El
permiso se comprueba antes de mirar si la ejecución existe: un rol sin permiso
recibe 403 y no puede sondear qué ejecuciones hay.

## Alcance fijado por tests

`tests/test_claude_adapter_scope.py` comprueba que:

- ningún módulo del slice importa `httpx`, `requests`, `urllib`, `socket`,
  `anthropic`, `openai`, `github`, `llm_provider` ni `git_provider`;
- **solo** `claude_code_executor.py` y `local_workspace_change_inspector.py`
  importan `subprocess`, y ambos están declarados con su motivo;
- en ningún módulo aparecen `shell=True`, `os.system`, `subprocess.call` ni
  `shlex`, y el ejecutor declara `shell=False` explícitamente;
- el ejecutor no copia el entorno del servidor y usa `start_new_session` y
  `killpg`;
- no aparecen `--add-dir`, `--dangerously-skip-permissions`,
  `--allow-dangerously-skip-permissions` ni `bypassPermissions`;
- no aparece `git commit`, `git push`, `git pull`, `git fetch`, `git merge` ni
  `git add`;
- no se nombra ninguna variable de credencial (`ANTHROPIC_API_KEY`,
  `OPENAI_API_KEY`, `GITHUB_TOKEN`, `AFA_API_KEYS`, `SSH_AUTH_SOCK`) salvo en la
  lista de exclusión explícita del ejecutor;
- la lista de módulos del slice está completa — un fichero nuevo sin revisar
  rompe la suite.

Y en la integración: que el repositorio principal queda idéntico byte a byte; que
el proceso no hereda variables del servidor; que la descripción y el prompt no
aparecen en el registro ni en la respuesta; y que los dos bloqueos se liberan
también cuando el agente falla o vence el plazo.

**Ningún test lanza Claude Code de verdad ni consume API**: el ejecutor se
sustituye por un doble. Es una condición del hito, no una comodidad.

## Riesgo residual asumido

1. **No hay aislamiento de red, y aquí es más grave que en el ADR 0009.** Claude
   Code *tiene* que hablar con la API de Anthropic, así que ni siquiera caben los
   ajustes cooperativos (`UV_OFFLINE`, `npm_config_offline`) que allí reducían el
   riesgo. La plataforma debe seguir en `127.0.0.1`, y el aislamiento real
   —contenedor o namespace— sigue siendo un hito posterior.
2. **La sesión OAuth en disco es una credencial de larga duración.** Vive con
   permisos restrictivos bajo un `HOME` propio, pero cualquier proceso del
   usuario `aifactory` puede leerla. Es el mismo riesgo residual que el ADR 0005
   asumió para `AFA_API_KEYS`, y el mismo detonante: si el entorno deja de ser de
   confianza, este es de los primeros cambios a hacer.
3. **Claude puede escribir cualquier cosa dentro del workspace**, incluidos
   ficheros de configuración que el Command Runner leerá después. Un
   `pyproject.toml` o un `package.json` manipulados por el agente afectan a un
   `test` posterior. Lo acota la revisión humana obligatoria antes del PR, que no
   ha cambiado.
4. **El prompt no es una barrera de seguridad.** Las prohibiciones que lleva
   —no hagas commit, no salgas del workspace— son instrucciones, y un modelo
   puede ignorarlas. Lo que de verdad las impone es la ausencia de `Bash`, el
   `cwd` comprobado y `GIT_SSH_COMMAND=false`. El prompt las repite para que el
   comportamiento esperado sea explícito, no porque se confíe en él.

## Consecuencias

**A favor**: la fábrica ya puede poner un agente a trabajar sin salir de un
workspace gestionado; ninguna credencial pasa por el entorno ni por `argv`; la
descripción usada en el prompt está criptográficamente atada a la ejecución que
la aprobó; y sigue sin haber base de datos.

**En contra**: una petición HTTP puede quedarse abierta quince minutos y obliga a
configurar cualquier proxy futuro; la sesión de Claude hay que prepararla a mano
y no se renueva sola; el `argv` está acoplado a una familia de versiones de
Claude Code; sin `Bash` el agente no puede comprobar su propio trabajo —lo hace
el Command Runner después—; y las líneas de los ficheros nuevos no se cuentan.
Las cinco son consecuencias buscadas, no efectos colaterales.
