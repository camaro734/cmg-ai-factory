# ADR 0018 — Plantilla de equipo editable desde el panel

Fecha: 2026-07-22
Estado: aceptado — la persistencia de las reasignaciones (punto 2) está
matizada por el [ADR 0021](0021-reasignaciones-fuera-del-arbol-desplegable.md):
ya no se escriben en los `agent.yaml`, sino en `state/team/overrides.json`.

## Contexto

Los roles de la fábrica (CTO, developer, security, reviewer, QA) se declaran en
`agents/<rol>/agent.yaml` (ADR 0013) y de ahí los carga el `YamlAgentCatalog` al
arrancar. Hasta ahora la pestaña **Equipo** del frontend no leía ese catálogo:
pintaba una copia estática hardcodeada (`frontend/src/lib/team.ts`,
`TEAM_ROSTER`). Esa copia **divergió** del backend cuando la reasignación de
proveedores (#51: security→openai, reviewer→gemini, qa→kimi) tocó los `agent.yaml`
pero no el frontend. Resultado: la UI mostraba `anthropic`/`claude-sonnet-5`
mientras el backend arrancaba con los proveedores reales.

Además no existía **ningún endpoint de catálogo** en el backend, y se quería
poder **gestionar la plantilla desde la interfaz** (cambiar proveedor/modelo de un
rol) sin editar YAML a mano ni reiniciar el backend.

## Decisión

1. **Fuente única de verdad.** Los `agent.yaml` siguen siendo la fuente de
   verdad, versionable en git. Se expone un endpoint de **lectura**
   `GET /api/v1/team` que devuelve el catálogo **realmente cargado** (rol, nombre,
   descripción, proveedor, modelo, modo de ejecución, y si el proveedor está
   fijado). La ruta `/api/team` del frontend pasa a consumirlo y se marca
   **dinámica** (nada de hornear el roster en el build). `TEAM_ROSTER` se reduce a
   textos de presentación que el backend no tiene (título de la tarjeta, fase del
   pipeline para el cálculo de participación).

2. **Edición auditada.** `PUT /api/v1/team/{rol}` (solo administración) cambia
   proveedor y modelo de un rol. Reglas **duras** en el dominio
   (`domain/services/team_rules.py`): el proveedor debe existir en el resolver y
   estar **activo con credencial en el panel**; el rol `developer` ejecuta con el
   Claude Code Adapter, así que su proveedor queda **fijo** (`anthropic`) y solo
   admite cambiar el modelo. El cambio se **escribe en el `agent.yaml`**
   (preservando comentarios) y el catálogo se **recarga en caliente** —y con él
   los agentes de rol sobre LLM— sin reiniciar. Si la escritura o la recarga
   fallan, se revierte el fichero y se devuelve un error claro.

3. **Selector de modelos vivo.** `GET /api/v1/providers/{id}/models` (solo
   administración) lista los modelos del proveedor llamando a su **API real** con
   la credencial del cofre (OpenAI/Kimi `/models`, Anthropic `/models`, Gemini
   `ListModels`). Respuesta normalizada (`id`, `display_name`), con **timeout
   corto**, **caché en memoria** de unos minutos y **degradación**: si el listado
   falla, la respuesta es `available=false` y el frontend cae a texto libre. Los
   errores **jamás** filtran la credencial ni el cuerpo del proveedor.

## Cambios en puertos y vocabulario (justificación del ADR)

Manteniendo el criterio de "puertos intactos salvo que un ADR lo justifique",
este trabajo introduce lo mínimo:

- **Puerto nuevo `TeamRoster`** (`domain/ports/team_roster.py`): leer la plantilla
  y reasignar un rol. Es el contrato que la aplicación necesita para tratar el
  catálogo como algo consultable y editable sin depender del adaptador YAML.
- **Puerto nuevo `ProviderModelCatalog`** (`domain/ports/provider_model_catalog.py`):
  listar modelos de un proveedor. Aísla la aplicación de `urllib` y del formato de
  cada API.
- **`GovernanceAction.ROSTER_UPDATED`**: una entrada más del vocabulario cerrado de
  auditoría de gobernanza (ADR 0016), igual que el 0017 añadió las de despliegue.
  La reasignación de un rol queda auditada ahí (quién, cuándo, qué proveedor/modelo),
  nunca una credencial. La columna `action` es `String(64)`: no hay migración.
- **Permisos `READ_TEAM` y `MANAGE_TEAM`** (`domain/entities/role.py`): leer la
  plantilla es un acto distinto de reasignar un rol, y solo se declaran porque
  ahora tienen comprobación. `READ_TEAM` lo tienen los tres roles; `MANAGE_TEAM`
  solo administración.
- **CORS**: la API gana su primer `PUT` alcanzable por el navegador solo a través
  de la ruta de Next (servidor→backend), como los `PUT` de proveedores; no se
  amplían métodos CORS del backend.

## Consecuencias

- La UI deja de mentir: refleja el catálogo real y permite gestionarlo.
- La recarga en caliente reasigna `app.state.agent_catalog` y `app.state.role_agents`
  de una sola vez (asignación de atributo, atómica en la práctica para el nivel de
  concurrencia de la plataforma, que escucha solo en `127.0.0.1` y serializa el
  trabajo pesado con un cerrojo global).
- La caché de modelos evita golpear las APIs de terceros en cada apertura del
  selector; su TTL corto acota la ventana de desactualización.
- Persistir en el propio `agent.yaml` tiene un efecto lateral en el checkout de
  origen: cada reasignación deja el árbol de trabajo con deriva sin confirmar, y
  el Workspace Manager exigía el origen limpio, así que un cambio legítimo desde
  la interfaz bloqueaba la creación de workspaces. Desde 2026-07 el guard tolera
  exactamente esa deriva (`workspace_rules.blocking_dirty_paths`): los worktrees
  nacen del estado confirmado y no la arrastran. Cualquier otra ruta sucia sigue
  bloqueando, y ahora el error las nombra. La deriva se reconcilia por el cauce
  normal de PRs, nunca con un commit del backend (la plataforma mantiene el
  invariante de no confirmar jamás en `main`).
