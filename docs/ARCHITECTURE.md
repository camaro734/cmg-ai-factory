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
- `GET /api/v1/projects` (lectura estática de `config/projects.yaml`)
- `POST /api/v1/orchestrator/plan` (planificación determinista, sin LLM)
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
| `GET /api/v1/projects` | permiso `read:projects` |
| `POST /api/v1/orchestrator/plan` | permiso `create:plan` |

| Rol | `read:projects` | `create:plan` |
|---|---|---|
| `viewer` | ✅ | ❌ |
| `operator` | ✅ | ✅ |
| `admin` | ✅ | ✅ |

Respuestas: sin credencial o con credencial desconocida, **401 idéntico**;
autenticado sin permiso, **403**. Los logs registran `principal_id`, rol, ruta y
resultado — nunca la clave, ni fragmentos, ni hashes.

> ⚠️ **Sigue faltando TLS y rate limiting.** La plataforma solo debe escucharse
> en `127.0.0.1` hasta que existan. Ver `docs/adr/0002-autenticacion-diferida.md`.
