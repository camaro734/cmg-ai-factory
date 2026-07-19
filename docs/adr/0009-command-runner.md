# ADR 0009 — Command Runner v1

- Estado: aceptada
- Fecha: 2026-07-19

## Contexto

El [ADR 0006](0006-project-manager.md) dejó el catálogo con los comandos de cada
proyecto declarados como **datos**, y dijo explícitamente que nada los ejecuta.
El [ADR 0007](0007-workspace-manager.md) dejó zonas de trabajo aisladas. El
[ADR 0008](0008-execution-engine.md) dejó ejecuciones que llegan hasta `prepared`
y ni un paso más.

Falta la pieza que ejecuta. Es la primera de la plataforma que **corre código de
un proyecto**, así que todo el diseño consiste en acotar exactamente qué código,
dónde, con qué entorno y durante cuánto tiempo.

## Decisión

Un Command Runner que ejecuta **únicamente** comandos declarados en
`allowed_commands`, dentro del workspace de una ejecución en estado `prepared`.

| Operación | Endpoint | Permiso |
|---|---|---|
| Lanzar | `POST /api/v1/executions/{execution_id}/commands/{command_name}` | `run:command` |
| Listar | `GET /api/v1/command-runs` | `read:command_runs` |
| Consultar | `GET /api/v1/command-runs/{run_id}` | `read:command_runs` |

Fuera de alcance en v1, sin excepción: comandos libres, cadenas de shell,
`compose_config`, Claude Code, cualquier LLM, modificar ficheros por cuenta de un
agente, commit, push, Pull Requests, GitHub, producción, ejecución paralela,
colas y reintentos automáticos.

## Lo que se ejecuta: nada que venga del cliente

El cuerpo de la petición tiene **un solo campo**: `run_request_id`. Ni el
comando como cadena, ni argumentos, ni directorio, ni variables de entorno.

El comando se elige por **nombre**, y el nombre pertenece a `CommandName`, un
conjunto cerrado de cinco valores. Lo que no es uno de esos cinco no llega
siquiera a mirarse contra el catálogo: se responde 404.

El `argv` y el `workdir` salen del catálogo tal cual están escritos. No se añade
nada, no se quita nada y no se interpola nada. La política de
`domain/services/command_policy.py` —que ya se aplica al cargar el catálogo— se
vuelve a aplicar **justo antes de ejecutar**: es barata, el catálogo se edita a
mano, y así este punto no depende de cuándo se validó.

**Nunca hay shell.** `shell=False` explícito, `argv` como lista, y ninguna cadena
de comando construida en ningún punto del código. Sin shell no hay nada que
inyectar. Un test comprueba que `shell=True`, `os.system` y `shlex` no aparecen
en ningún módulo del runner.

## Dónde se ejecuta: el repositorio principal, descartado cinco veces

La ruta **nunca llega desde el cliente**. Se resuelve en cadena:

```
execution_id → ejecución (prepared) → workspace_id → workspace gestionado → ruta
```

Y sobre esa ruta, cinco comprobaciones independientes, todas en
`domain/services/command_target.py`:

1. Está **estrictamente dentro** del `workspace_path` del proyecto, con las rutas
   resueltas antes de comparar: un enlace simbólico que apuntara fuera no puede
   colarse como si estuviera dentro.
2. **No es** el `local_path` del proyecto, ni cuelga de él, ni lo contiene.
3. Aparece en `git worktree list --porcelain` y **no** es la entrada principal.
4. Su rama empieza por `ai/` y no es la rama principal.
5. Es **la rama de esta ejecución**, no otra cualquiera.

Cualquiera de las cinco bastaría en el camino normal. Existen las cinco porque la
que falle no debe ser la única. Además, el workspace debe tener registro de la
fábrica: uno no gestionado no se toca, igual que en el ADR 0007.

Un test del catálogo real comprueba que, para los tres proyectos,
`workspace_path` y `local_path` no se solapan. Si alguien los cambiara, la
contención dejaría de ser una defensa redundante para ser la única.

## Cuándo: solo desde `prepared`

`prepared` es el único estado desde el que se ejecuta. Las ejecuciones en
`pending_approval`, `ready`, `preparing_workspace`, `cancelled` o `failed` se
rechazan con 409.

Esto cambia lo que significaba `prepared` en el ADR 0008 —allí era terminal
porque lo siguiente era ejecutar—: sigue siendo terminal **como estado de la
ejecución**, y ahora es además la precondición del runner. La ejecución no cambia
de estado por lanzar comandos: un `CommandRun` es un registro aparte.

## Identificador

```
run--<comando>--<sha256 del run_request_id, 12 hex>
run--test--4f2a9c1b77de
```

El `run_request_id` es **obligatorio** y lo aporta quien llama. La unicidad del
identificador es la defensa real contra duplicados, y la arbitra el sistema de
ficheros con `O_EXCL`.

Consecuencia buscada: **relanzar un comando exige un `run_request_id` nuevo**. Un
resultado anterior no se sobrescribe nunca, y un relanzamiento es siempre una
decisión explícita que queda registrada aparte. Es la misma regla de reintentos
del ADR 0008.

Sin puntos ni barras: llega por URL y da nombre a un fichero del registro.

## Estados

```
  lanzar ──> running ──┬──> succeeded   (código de salida 0)
                       ├──> failed      (cualquier otro desenlace)
                       └──> timed_out   (interrumpido por plazo)
```

**Cuatro estados, todos alcanzables.** No existen `pending` ni `cancelled`: sin
cola no hay nada esperando, y sin ejecución en segundo plano no hay nada que
cancelar. Un estado que no se puede alcanzar es un estado que miente sobre lo que
el sistema sabe hacer — mismo criterio que el ADR 0008 aplicó a `blocked`. Se
añadirán cuando exista la ejecución en segundo plano que los hace posibles.

Los tres finales son terminales. Un test recorre las **16 combinaciones** y exige
que solo pasen las tres salidas de `running`.

Una ejecución de comando `timed_out` **no guarda código de salida**: el que
devolvería el sistema es el de la señal, y guardarlo haría creer que el comando
terminó por su cuenta.

## Plazos

| comando | plazo |
|---|---|
| `lint`, `typecheck` | 120 s |
| `test`, `build` | 300 s |

Viven en el dominio, no en `config/projects.yaml`: un plazo es una decisión de
seguridad, y el catálogo se edita a mano. Un test exige que **ningún** comando se
quede sin plazo — un hueco significaría ejecución sin límite.

Vencido el plazo se manda `SIGTERM` **al grupo de procesos**, se espera cinco
segundos y se manda `SIGKILL`. Por eso el proceso se lanza con
`start_new_session=True`: sin eso se mataría solo al hijo directo, y los nietos
—el `pytest` que lanza `uv`, el `next build` que lanza `npm`— seguirían vivos.

### La petición HTTP se mantiene abierta

Sin colas ni workers, `POST` responde cuando el comando termina: hasta cinco
minutos. Se acepta en v1. La alternativa —ejecución en segundo plano y sondeo—
exige exactamente la infraestructura que el ADR 0003 descartó.

## Concurrencia: un comando por ejecución

Un fichero de bloqueo por `execution_id` en `/opt/cmg-ai-factory/state/locks/`,
creado con `O_CREAT | O_EXCL`. La exclusividad la arbitra el sistema de ficheros,
no una comprobación previa que otra petición pueda adelantar.

Si ya hay uno tomado: **409, no se lanza otro proceso y no se toca el bloqueo
existente.**

Se libera en un `finally`, así que se suelta también si el comando falla, si
vence el plazo o si salta una excepción. Un bloqueo que solo se soltara en el
camino feliz no sería un bloqueo, sería una fuga.

**Contenido**: PID y fecha de inicio. Nada más: ni rutas, ni identidades, ni nada
que se parezca a un secreto.

**Bloqueo huérfano**: si el proceso muere sin liberar, el fichero queda, y en v1
**no se borra automáticamente** — ni siquiera comprobando si el PID sigue vivo,
porque un PID se reutiliza y borrar el bloqueo de un comando que en realidad
sigue corriendo es justo el fallo que el bloqueo existe para evitar. Decide una
persona. Mismo criterio que los registros huérfanos del ADR 0007.

Dos comandos sobre el mismo workspace se pisarían de verdad: `.pytest_cache`,
`node_modules/.cache` y `.next` son estado compartido.

## Entorno: construido desde cero

**No se hereda `os.environ`.** Se parte de un diccionario vacío y se añade una
lista explícita:

```
PATH (de configuración validada)   HOME (propio de la fábrica)
LANG  LC_ALL  TZ                   CI  NO_COLOR  TERM
PYTHONDONTWRITEBYTECODE  PYTHONUNBUFFERED
GIT_TERMINAL_PROMPT=0  GIT_ASKPASS=  GIT_SSH_COMMAND=false  GIT_OPTIONAL_LOCKS=0
UV_OFFLINE  UV_NO_SYNC  npm_config_offline  npm_config_audit
npm_config_fund  npm_config_update_notifier
```

Explícitamente **fuera**: `AFA_API_KEYS`, las claves de proveedores de LLM,
`SSH_AUTH_SOCK` y todo lo demás del proceso servidor. Un test compara el
diccionario completo con esta lista: crecer sin justificarlo rompe la suite.

`PATH` se declara en configuración y se **valida al arrancar**: solo directorios
absolutos, y nunca `.`. Un directorio relativo se resolvería contra el workspace
—donde un agente puede escribir— y convertiría cualquier fichero ejecutable de
ahí en un binario candidato.

`HOME` apunta a un directorio de la fábrica, no al del usuario: las herramientas
necesitan dónde escribir cachés, y ese sitio no debe ser donde viven `~/.ssh` y
`~/.config`.

## Salida: acotar → redactar → recortar

1. **Acotar.** `stdout` y `stderr` van a ficheros temporales, no a memoria:
   `communicate()` sobre un `build` verboso puede traerse cientos de megabytes al
   backend. De cada flujo se leen 32 KiB de cabecera y 32 KiB de cola, y el resto
   se descarta sin llegar a cargarse. La cola importa: el error suele estar en las
   últimas líneas. Los temporales se borran siempre.
2. **Redactar** (`domain/services/output_safety.py`, función pura):
   - rutas conocidas → `<workspace>`, `<repo>`, `<workspaces>`, sustituidas de la
     más larga a la más corta para que una contenida en otra no rompa la mayor;
   - cualquier ruta absoluta que sobreviva → `<ruta>`;
   - valores con nombre de credencial (`api_key`, `token`, `password`, `secret`,
     `authorization`…), credenciales de forma reconocible (`ghp_`, `sk-`, `AKIA`,
     JWT) y bloques `BEGIN PRIVATE KEY` → `<redactado>`;
   - **las rutas relativas se conservan**: son la parte útil de un pytest o un
     ruff, y no revelan nada de la máquina.
3. **Recortar** a 8 KiB por flujo, conservando cabeza y cola, con una marca de
   cuántos bytes se omitieron.

El orden no es estilo. Recortar antes de redactar podría partir un secreto por la
mitad y dejar visible la primera mitad.

`CommandOutput` codifica el límite y la ausencia de rutas como **invariantes de
su constructor**: un registro con más de 8 KiB por flujo, o con `/opt/`, `/home/`,
`/root/`, `/etc/`, `/var/`, `/srv/` o `/usr/` dentro, no se puede construir. La
lista de prefijos la comparten la redacción y la invariante, para que no puedan
discrepar.

## Registro sin base de datos

Un JSON por ejecución de comando en `/opt/cmg-ai-factory/state/command_runs/`,
con las mismas garantías que los registros anteriores: escritura atómica, `0700`
el directorio, `0600` los ficheros, marca `managed_by`, `save_new` con
`O_CREAT | O_EXCL`, y los registros ilegibles o ajenos se omiten en lugar de
romper el listado.

Se guarda: `run_id`, `run_request_id`, `execution_id`, `workspace_id`,
`project_key`, `command_name`, estado, `timeout_seconds`, `started_at`,
`finished_at`, `exit_code`, `duration_ms`, `requested_by` y la salida resumida.

**No se guarda**: rutas absolutas, variables de entorno, el `argv` ejecutado
—vive en el catálogo, que es la fuente de verdad y exige `read:project_commands`—
ni la salida completa.

El estado se persiste **antes** de lanzar el proceso: si el servidor cae a mitad,
queda el rastro en `running` y se ve al consultar. No se recupera solo.

## Decisiones tomadas explícitamente

### D1 — `compose_config` no se ejecuta

Está declarado en los tres proyectos, y en `erp` es el **único** comando. Aun
así, el runner lo rechaza con 409.

Hablar con el socket de Docker equivale en la práctica a tener privilegios
elevados sobre la máquina: un contenedor puede montar el sistema de ficheros del
anfitrión. Sigue en el catálogo porque es información verdadera sobre el
proyecto; lo que no es, es ejecutable desde aquí. Un test comprueba las dos
cosas a la vez: que sigue declarado y que está bloqueado.

Consecuencia asumida: en `erp` no hay hoy ningún comando ejecutable.

### D2 — No hay aislamiento de red, y no se dice lo contrario

`UV_OFFLINE`, `npm_config_offline` y las tres variables de git **reducen** el
riesgo de que un comando salga a internet. **No son aislamiento**: son ajustes
cooperativos que una herramienta puede ignorar, y no impiden que un `postinstall`
invoque un cliente HTTP.

Por tanto:

- **Command Runner v1 no ofrece aislamiento real de red.**
- La plataforma debe seguir escuchando solo en `127.0.0.1`.
- Los repositorios y los comandos que se ejecutan **deben ser de confianza**: un
  comando declarado en el catálogo puede hacer lo que quiera dentro de los
  permisos del usuario `aifactory`.
- El aislamiento real —contenedor o namespace de red— es un hito posterior.

Ni la API ni la documentación afirman que la red esté bloqueada. Con cachés
frías, `test` y `build` fallarán en lugar de descargar: es el fallo correcto.

### D5 — Capacidades

- `test` exige que el proyecto declare `run_tests`. Esa capacidad ya existe y
  significa exactamente esto.
- `lint`, `typecheck` y `build` se ejecutan si están declarados en el catálogo:
  estar en `allowed_commands` **ya es** la autorización.
- No se añade una capacidad genérica `run_commands`: obligaría a tocar los tres
  proyectos sin añadir ninguna garantía que el catálogo no dé ya.

El catálogo sigue siendo la única fuente de verdad.

## Permisos

| Rol | `read:command_runs` | `run:command` |
|---|---|---|
| `viewer` | ❌ | ❌ |
| `operator` | ✅ | ❌ |
| `admin` | ✅ | ✅ |

Dos permisos, no uno. Lanzar un comando ejecuta código de un proyecto dentro de
un workspace; leer el resultado no ejecuta nada. Con permisos distintos se puede
retirar uno sin retirar el otro.

`requested_by` sale **siempre** de la credencial autenticada, nunca del cuerpo.
El permiso se comprueba antes de mirar si la ejecución existe: un rol sin permiso
recibe 403 y no puede sondear qué ejecuciones hay.

## Alcance fijado por tests

`tests/test_command_runner_scope.py` comprueba que:

- ningún módulo del runner importa `httpx`, `requests`, `urllib`, `socket`,
  `anthropic`, `openai`, `github`, `llm_provider` ni `git_provider`;
- **solo** `sandboxed_command_executor.py` importa `subprocess`;
- en ningún módulo aparecen `shell=True`, `os.system`, `subprocess.call` ni
  `shlex`, y el ejecutor declara `shell=False` explícitamente;
- el ejecutor no copia el entorno del servidor y usa `start_new_session` y
  `killpg`;
- no aparece `git commit`, `git push`, `git pull`, `git fetch` ni `git merge`;
- no se menciona Claude Code;
- la lista de módulos del runner está completa — un fichero nuevo sin revisar
  rompe la suite.

Y en la integración: que el repositorio principal queda idéntico byte a byte, en
su rama y limpio; que el proceso no hereda variables del servidor; que la salida
no contiene rutas absolutas; y que el bloqueo se libera también cuando el comando
falla o vence el plazo.

Es deliberado que estos tests fallen aunque el código funcione: comprueban
alcance, no comportamiento.

## Seguridad de red: el ADR 0002 sigue abierto

**Siguen faltando TLS y rate limiting.** La plataforma debe continuar escuchando
solo en `127.0.0.1`. Ver D2.

## Riesgo residual asumido

El comando corre como el usuario `aifactory`, con acceso al disco de ese usuario.
Un `pytest` malicioso en un workspace podría leer lo que ese usuario pueda leer.
El vector exige código malicioso ya confirmado en el repositorio base del
proyecto, porque el workspace es un worktree de una rama `ai/*` creada por la
fábrica sobre un repositorio nuestro. Se mitiga con `HOME` propio y entorno
mínimo; endurecerlo de verdad es el hito de aislamiento (D2).

## Consecuencias

**A favor**: los comandos del catálogo dejan de ser solo datos; nada de lo que
manda el cliente influye en qué se ejecuta ni dónde; el repositorio principal
está protegido por cinco comprobaciones independientes; la salida no puede
llevar rutas ni secretos por invariante, no por cuidado; y sigue sin haber base
de datos.

**En contra**: una petición HTTP puede quedarse abierta cinco minutos; `erp` se
queda sin ningún comando ejecutable; un `run_request_id` quemado obliga a usar
otro; un bloqueo huérfano requiere intervención manual; y no hay aislamiento de
red, así que la confianza en los repositorios sigue siendo un supuesto y no una
garantía. Las cinco son consecuencias buscadas, no efectos colaterales.
