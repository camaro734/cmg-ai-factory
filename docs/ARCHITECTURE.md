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

## Project Manager

`config/projects.yaml` es la **única fuente de verdad** del catálogo de
proyectos. Ningún módulo lo lee directamente: el acceso pasa por el puerto
`ProjectCatalog` (ver [ADR 0006](adr/0006-project-manager.md)). Dos tests
estructurales lo garantizan.

El catálogo describe por proyecto: metadatos, rutas locales, repositorio Git,
rama principal, `toolchain`, `allowed_commands`, `capabilities` y
`preferred_agents`.

**Los comandos son listas de argumentos, nunca cadenas de shell**, y solo se
declaran los verificados en cada repositorio. En este hito son **datos: nada
los ejecuta**.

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

## Estado actual

Implementado:

- `GET /health` (público) y `GET /api/v1/status` (autenticado)
- Project Manager: catálogo, detalle, estado Git de solo lectura y comandos
- `POST /api/v1/orchestrator/plan` (planificación determinista, sin LLM)
- Workspace Manager: crear, listar, consultar y eliminar worktrees `ai/*`
- Autenticación por API key y autorización por rol
- Validación de configuración en el arranque
- Logging estructurado (JSON fuera de desarrollo)

Definido pero **sin implementar** (stubs que lanzan `NotImplementedAdapterError`):

- Proveedores de LLM: OpenAI, Anthropic (Claude), Kimi
- Proveedor Git: GitHub
- `TaskRepository` (sin persistencia)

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

Crear y eliminar workspaces **escribe en un repositorio**: por eso se reservan a
`admin`. Ver [ADR 0007](adr/0007-workspace-manager.md).

Respuestas: sin credencial o con credencial desconocida, **401 idéntico**;
autenticado sin permiso, **403**. Los logs registran `principal_id`, rol, ruta y
resultado — nunca la clave, ni fragmentos, ni hashes.

> ⚠️ **Sigue faltando TLS y rate limiting.** La plataforma solo debe escucharse
> en `127.0.0.1` hasta que existan. Ver `docs/adr/0002-autenticacion-diferida.md`.
