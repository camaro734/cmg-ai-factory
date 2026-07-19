# ADR 0007 — Workspace Manager sobre Git worktrees

- Estado: aceptada
- Fecha: 2026-07-19

## Contexto

El [ADR 0006](0006-project-manager.md) dejó el catálogo listo y explícitamente
sin ejecutar nada. `AGENTS.md` exige que todo trabajo de un agente ocurra en una
rama `ai/*` dentro de un worktree independiente, nunca sobre `main` ni sobre el
árbol de trabajo principal.

Falta la pieza que prepara esa zona aislada. Es la primera de la plataforma que
**escribe**.

## Decisión

Un Workspace Manager que crea, lista, consulta y elimina worktrees de Git bajo
el `workspace_path` de cada proyecto, con una rama `ai/*` propia.

Cuatro operaciones, y ninguna más:

| Operación | Endpoint | Rol |
|---|---|---|
| `create_workspace` | `POST /api/v1/workspaces` | `admin` |
| `list_workspaces` | `GET /api/v1/workspaces` | `operator` |
| `get_workspace` | `GET /api/v1/workspaces/{id}` | `operator` |
| `remove_workspace` | `DELETE /api/v1/workspaces/{id}` | `admin` |

Fuera de alcance en v1, sin excepción: ejecutar código, ejecutar tests, llamar a
un LLM, modificar ficheros del proyecto, GitHub API, commits, push, Pull
Requests y base de datos.

## Qué se escribe exactamente

Crear un workspace escribe **solo**:

- `refs/heads/<rama>` — la rama nueva,
- `.git/worktrees/<nombre>` — los metadatos del worktree,
- el directorio del workspace, bajo `workspace_path`.

**No** se tocan `main`, el árbol de trabajo principal, el índice del repositorio
principal ni ningún fichero versionado. Hay un test que compara el contenido del
repositorio principal antes y después y comprueba que sigue en `main` y limpio.

## Identificador

```
<proyecto>--<slug legible>--<sha256 de la rama, 12 hex>
erp--feat-workspace-manager--bcc9913ce2d7
```

Determinista: mismo proyecto y misma rama dan siempre el mismo identificador.

El hash **no es un secreto**: existe porque el slug es lossy. `ai/feat/x` y
`ai/feat-x` producen el mismo slug, y sin el hash colisionarían en la misma
ruta. Sustituir `/` por `-` a secas, que fue la primera idea, no era seguro.

El identificador no admite puntos ni barras. Llega por URL y se usa como nombre
de directorio: no debe poder expresar una travesía de rutas.

## Registro sin base de datos

Un JSON por workspace en `/opt/cmg-ai-factory/state/workspaces/<id>.json`.

Se descartó la alternativa de guardar el marcador dentro de
`.git/worktrees/<nombre>/`: habría acoplado la plataforma a la estructura
interna de Git.

- Escritura **atómica**: temporal en el mismo directorio y `os.replace`.
- Permisos **0700** el directorio, **0600** los ficheros.
- **Sin secretos**: proyecto, rama, rama base, ruta, fecha y quién lo pidió.
- Marca `managed_by: cmg-ai-factory`. **Sin esa marca, un worktree se considera
  no gestionado y nunca se elimina.**

Git sigue siendo la autoridad sobre *qué worktrees existen*; el registro solo
añade lo que Git no sabe. Cuando ambos discrepan:

| Situación | Comportamiento |
|---|---|
| JSON sin worktree | Warning de **registro huérfano**. No se borra nada. |
| Worktree sin JSON | **No gestionado**. Ni aparece en el listado ni se elimina. |

**En v1 no hay limpieza automática de ninguno de los dos casos.** Borrar solo
estado que no entendemos es exactamente lo que no queremos hacer.

## Comandos Git permitidos

Lista blanca propia, que fija también el sub-subcomando de `worktree`:

```
worktree list --porcelain    rev-parse (comprobar ramas)
worktree add                 status --porcelain
worktree remove              branch --show-current
```

Prohibidos y no alcanzables: `fetch`, `pull`, `push`, `clone`, `remote`,
`checkout`, `switch`, `commit`, `merge`, `rebase`, `reset`, `clean`,
`submodule`.

### Por qué un adaptador nuevo y no ampliar el inspector

`LocalRepositoryInspector` está documentado como de solo lectura y tiene su
propia lista blanca. Añadirle `worktree` le habría dado capacidad de escritura
sin que se notara al leerlo. Son dos adaptadores con dos listas blancas, y un
test comprueba que la del inspector **no** ha crecido.

### Por qué no se ejecuta `git worktree prune`

Es una limpieza global: podría afectar a entradas de worktrees que no gestiona
la fábrica. Se crea el worktree concreto y se elimina el worktree concreto.
Nada más.

### Sin red, y comprobado

Mismo entorno endurecido que el inspector: `GIT_SSH_COMMAND=false`,
`GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=`. Si algo intentara salir a la red,
**falla en lugar de conectarse**.

Un test registra todos los comandos git invocados durante un ciclo completo
—crear, consultar, listar, eliminar— y exige que cada uno esté en la lista
blanca, que ninguno sea de red y que el entorno vaya blindado.

## Validaciones al crear

1. El proyecto declara la capacidad `create_workspace`.
2. La rama empieza por `ai/` y tiene forma válida.
3. La rama no es la rama principal.
4. La ruta calculada queda dentro del `workspace_path` del proyecto.
5. No existe ya un workspace registrado con ese identificador.
6. La ruta está libre.
7. La rama no existe ya en el repositorio.
8. La rama base **existe localmente** — si no, error; no se hace `fetch`.
9. El repositorio de origen está **limpio**.

Si el registro fallara tras crear el worktree, se deshace el worktree: un
worktree sin registro sería un huérfano no gestionable.

## Validaciones al eliminar

Se rechaza con **409** si el workspace tiene cambios, contiene ficheros sin
seguimiento, no tiene registro de la fábrica, no aparece en `git worktree list`,
su ruta cae fuera de `workspace_path`, corresponde al worktree principal o su
rama no empieza por `ai/`.

Las rutas se resuelven —siguiendo enlaces simbólicos— **antes** de comparar, para
que un enlace dentro del área no sirva de escape.

Nunca se usan `--force`, `rm -rf`, `shutil.rmtree` ni `git branch -D`. Borra
`git worktree remove`, y solo sobre una ruta que Git reconoce como worktree
suyo. `--force` se rechaza en cualquier posición de los argumentos: el descarte
explícito de cambios está fuera de alcance en v1, así que no debe ser ni
expresable.

**Tras eliminar el worktree, la rama se conserva.** Borrarla podría perder
commits. Consecuencia asumida: quedan ramas `ai/*` que hay que limpiar a mano.

## Seguridad de red: el ADR 0002 sigue abierto

Este hito cumple la condición de salida nº 3 del
[ADR 0002](0002-autenticacion-diferida.md): ya hay un endpoint que crea ramas.
La autenticación existe desde el [ADR 0005](0005-autenticacion-api-keys.md).

**Siguen faltando TLS y rate limiting, y no se implementan aquí.** La plataforma
debe continuar escuchando únicamente en `127.0.0.1`. No se habilita acceso
externo de ninguna forma.

## La API no expone rutas

Ninguna respuesta incluye rutas absolutas, ni siquiera para `admin`. Se
devuelven `workspace_id`, `project_key`, `branch`, `base_branch`, `exists`,
`clean`, `created_at`, `created_by` y `warnings`.

Las rutas completas solo aparecen en los logs del servidor, y el stderr de git
—que puede contenerlas— nunca sale en una respuesta HTTP: los 409 llevan
mensajes escritos por nosotros.

`created_by` procede de la identidad autenticada, **no del cuerpo de la
petición**: nadie puede atribuir un workspace a otra persona.

## CORS

Los métodos admitidos pasan de `["GET"]` a `["GET", "POST", "DELETE",
"OPTIONS"]`: exactamente los que usa la API de hoy, enumerados a mano.

**Nunca `"*"`.** `PUT` y `PATCH` no existen en esta API y no deben anunciarse
como válidos; añadir un método exige tocar esa línea, y eso se ve en el diff.

Los **orígenes no se amplían**: sigue solo el frontend de desarrollo declarado
en la configuración. Esto no expone la plataforma —CORS es una defensa de
navegador, no de servidor— y no sustituye a la autenticación: un preflight que
pasa no implica que la petición real esté permitida, y hay un test que lo fija.

## Concurrencia

Dos creaciones simultáneas pueden pasar las validaciones a la vez. En v1 se
acepta que Git resuelva la colisión —rechaza la segunda rama o ruta— y el fallo
se traduce a un 409 claro. Sin bloqueo propio.

## Consecuencias

**A favor**: los agentes ya tienen dónde trabajar sin tocar `main` ni el
repositorio principal; las reglas de borrado están codificadas y probadas, no
confiadas al cuidado de quien llama; y sigue sin haber base de datos.

**En contra**: hay estado en disco fuera de Git, con la posibilidad de deriva
que eso trae —mitigada porque Git manda y el registro solo complementa—; quedan
ramas `ai/*` huérfanas tras cada eliminación; y no hay forma de descartar
cambios desde la API, así que un workspace sucio se limpia a mano hasta que
exista una operación explícita de descarte.

### Nota sobre un test estructural

`test_solo_el_adaptador_lee_ficheros_del_disco` pasa a admitir **dos**
adaptadores: el catálogo YAML y el registro de workspaces. La distinción se
mantiene donde importa —solo el catálogo puede importar `yaml`— y la lista está
marcada en el propio test para que no crezca sin justificación.
