# ADR 0006 — Project Manager y catálogo único

- Estado: aceptada
- Fecha: 2026-07-18

## Contexto

Hasta ahora los datos de proyecto estaban repartidos: `config/projects.yaml`
tenía rutas, `AGENTS.md` describía entornos en prosa y la entidad `Project`
guardaba un subconjunto. Cada consumidor nuevo habría añadido su propia copia.

Con la ejecución de agentes a la vista, esa dispersión es peligrosa: un agente
que decide dónde clonar o qué comando lanzar a partir de información desfasada
actúa sobre el sitio equivocado.

## Decisión

`config/projects.yaml` es la **única fuente de verdad** del catálogo, y el
acceso pasa siempre por el puerto `ProjectCatalog`.

### Por qué un único fichero versionado

1. **Auditable en el diff**: cambiar qué puede tocar un agente es un commit
   revisable, no una fila en una base de datos.
2. **Revisable por humanos** antes de fusionar, que es donde importa.
3. **Sin estado que migrar** cuando llegue la persistencia.

Dos tests estructurales lo sostienen: solo el adaptador importa `yaml`, y solo
él abre ficheros. Cualquier módulo que empiece a leer por su cuenta rompe la
suite.

### Por qué los comandos son listas, no cadenas de shell

Un comando como cadena obliga a pasar por un shell para ejecutarlo, y un shell
interpreta `;`, `|`, `$( )` y `>`. Una lista de argumentos se entrega
directamente al proceso: **no hay shell, así que no hay nada que inyectar**.

```yaml
argv: [pytest, -q]        # bien
argv: "pytest -q"         # rechazado al arrancar
```

La validación va más allá igualmente —metacaracteres, `sudo`, binarios
destructivos, rutas absolutas, interpolación de variables, secretos
incrustados— porque el catálogo se edita a mano y un comando peligroso no
debería llegar ni a estar declarado. **En este hito los comandos son datos:
nada los ejecuta.**

### Por qué solo se declaran comandos verificados

El catálogo describe lo que el repositorio tiene, no lo que nos gustaría que
tuviera. Al inspeccionar los proyectos reales:

| Proyecto | Comandos verificados |
|---|---|
| factory | test, lint, typecheck, build, compose_config |
| erp | **solo** compose_config |
| telemetry | lint, typecheck, build, compose_config |

**El ERP no tiene pruebas**: ni carpeta de tests, ni `pytest` en
`requirements.txt`, ni `pyproject.toml`, ni scripts en `package.json`. Por eso
no declara comando `test` y su capacidad `run_tests` es falsa. Inventar
`["pytest"]` habría producido un catálogo que miente y un agente que falla al
primer intento.

Una capacidad exige su prerrequisito, comprobado al arrancar:

| Capacidad | Requiere |
|---|---|
| `read` | `local_path` |
| `create_workspace` | `workspace_path` |
| `modify_code` | `local_path` y `production_access: false` |
| `run_tests` | comando `test` **y** `toolchain.test_framework` |
| `open_pull_request` | `repository` |

### Por qué el estado Git es de solo lectura

Consultar el estado de un repositorio no debe cambiarlo. El puerto
`RepositoryInspector` no expone ninguna operación de escritura, y el adaptador
se defiende en tres capas:

1. Una lista blanca de subcomandos (`rev-parse`, `branch`, `status`, `remote`,
   `rev-list`); cualquier otro lanza antes de llegar a `subprocess`.
2. Entorno con `GIT_TERMINAL_PROMPT=0`, `GIT_ASKPASS=` y `GIT_SSH_COMMAND=false`:
   si algo intentara salir a la red, **falla en vez de conectarse**.
3. Un test que registra todos los subcomandos invocados durante una inspección
   y exige que estén en la lista blanca, más otro que comprueba que el
   repositorio queda byte a byte igual.

### Por qué no se hace fetch

`ahead`/`behind` se calculan contra `refs/remotes/origin/<rama>`, una referencia
**que ya está en disco**. Nunca se trae.

Un `fetch` implicaría red, credenciales SSH y latencia impredecible dentro de
una petición HTTP, y podría fallar por motivos ajenos al usuario. Peor: sería un
efecto lateral en un endpoint de lectura, y quien lo llama no espera que su
consulta modifique el repositorio.

Si la referencia no existe, `ahead`/`behind` quedan a `null` y se añade un
warning. **No saber es un dato legítimo, no un error 500.**

## Límites de seguridad

- Ninguna respuesta de la API expone `local_path`, `workspace_path` ni la URL
  del repositorio. Los schemas simplemente no tienen esos campos, y un test
  recorre las respuestas comprobando que no aparecen.
- Los comandos completos exigen rol `admin`: revelan cómo se construye y prueba
  cada proyecto.
- Las rutas del catálogo deben estar dentro de `/opt/cmg-ai-factory`, resueltas
  antes de comparar para que `..` no sirva de escape.
- `production_access: true` impide arrancar, conforme a `SECURITY_POLICY.md`.
- Los remotos se validan como SSH `git@host:owner/repo.git`. El host es un alias
  de `~/.ssh/config` (`github-erp`, `github-telemetry`), no `github.com`:
  **exigir `github.com` rechazaría los repositorios reales de CMG**.

## Relación con el futuro Workspace Manager

Este hito deja el catálogo listo y no ejecuta nada. El Workspace Manager, cuando
llegue, tomará de aquí:

- `workspace_path` para decidir dónde crear el worktree,
- `default_branch` como base de las ramas `ai/*`,
- `capabilities` para saber si el proyecto admite `create_workspace` y
  `modify_code`,
- `allowed_commands` para saber qué puede ejecutar tras el cambio.

El Task Runner y la integración multi-LLM consumirán `preferred_agents`, hoy
metadato sin consumidor. Se declara ahora para que el catálogo sea el sitio
donde se decide qué modelo usa cada rol en cada proyecto, en lugar de
esparcirlo por el código.

**El orden importa**: el catálogo describe antes de que nada actúe. Ejecutar
comandos, crear ramas o abrir PRs queda explícitamente fuera de alcance.

## Consecuencias

**A favor**: un único sitio que revisar para saber qué puede tocar la fábrica;
invariantes verificadas al arrancar en vez de descubiertas en producción; el
hueco de pruebas del ERP queda visible en lugar de disimulado.

**En contra**: el catálogo hay que mantenerlo a mano y puede desfasarse
respecto a los repositorios —`remote_matches_catalog` detecta una parte de ese
desfase, pero no los comandos—; y cambiar de proyecto exige un commit en la
plataforma, no una llamada a la API. Es deliberado: editar el catálogo por API
convertiría en dato en caliente justo lo que queremos que sea revisable.
