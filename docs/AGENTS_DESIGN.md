# Diseño multi-agente

> La planificación determinista, los agentes de rol sobre LLM
> ([ADR 0013](adr/0013-agentes-de-rol-sobre-llm.md)) y el **motor que orquesta
> el ciclo completo** —el pipeline del [ADR 0014](adr/0014-pipeline.md), con su
> bucle de corrección ([ADR 0015](adr/0015-bucle-de-correccion.md))— están
> implementados y en uso.

## Modelo

Un **agente** es la combinación de un rol, un proveedor de LLM y un conjunto de
capacidades. Se declara en `agents/<rol>/agent.yaml` — de forma declarativa, para
que añadir o auditar un agente no requiera tocar código. El catálogo
(`infrastructure/config_files/yaml_agent_catalog.py`) lo carga y lo valida al
arrancar.

Cada agente declara además su **modo de ejecución**: `llm_provider` (CTO,
seguridad, revisor: hablan con un `LLMProvider` y solo leen contexto y devuelven
datos tipados, ver [ADR 0013](adr/0013-agentes-de-rol-sobre-llm.md)) o
`claude_code_adapter` (developer, qa: escriben código a través del Claude Code
Adapter, [ADR 0010](adr/0010-claude-code-adapter.md)). Un agente de rol sobre LLM
**nunca** modifica ficheros ni ejecuta comandos.

## Roles

| Rol | Cometido | Escribe código |
|---|---|---|
| `cto` | Descompone la petición, decide alcance y prioridades. | No |
| `researcher` | Investigación previa aprobable, con búsqueda web saneada ([ADR 0020](adr/0020-rol-investigador.md)). | No |
| `designer` | Fase de diseño aprobable con mockup ([ADR 0019](adr/0019-rol-disenador-y-fase-de-diseno.md)). | No |
| `security` | Revisa el diff real del workspace; su veto detiene el pipeline. | No |
| `developer` | Implementa el cambio en un worktree aislado (Claude Code Adapter). | Sí |
| `reviewer` | Revisa el diff y redacta el informe. | No |
| `qa` | En el pipeline, hoy es una **regla determinista** que evalúa los resultados de las verificaciones; su `agent.yaml` declara la ambición futura (escribir tests vía adaptador). | Hoy no |

**De dónde sale el modelo de cada rol.** Los roles sobre LLM usan el catálogo
de `agents/<rol>/agent.yaml` más las reasignaciones del panel (ADR 0018/0021).
**Excepción conocida**: el modelo con el que se lanza el **developer** lo
resuelven el pipeline y el Execution Engine desde `preferred_agents` de
`config/projects.yaml`, no desde el panel — si ambos difieren, el panel muestra
una cosa y se lanza otra. Está pendiente unificarlo en el catálogo.

## Planificación (implementada)

`POST /api/v1/orchestrator/plan` clasifica la petición con reglas deterministas
—**sin LLM**, ver [ADR 0004](adr/0004-orchestrator-determinista.md)— y devuelve
el proyecto, el agente, el modelo recomendado, el riesgo, los pasos propuestos y
si hace falta aprobación humana antes de empezar.

El agente se selecciona en este orden: `security` si el plan queda bloqueado →
`qa` ante señales de pruebas → `reviewer` ante señales de revisión → `cto` si la
petición es ambigua o no identifica proyecto → `security` si el riesgo es alto →
`developer` en el resto de casos.

Planificar no es ejecutar: el Orchestrator v1 no crea ramas, no toca
repositorios externos y no llama a ningún proveedor.

## Ciclo de vida de una tarea

Sigue el flujo obligatorio de `AGENTS.md`:

```
petición
  └─> cto: identifica proyecto y descompone
       └─> se crea rama ai/<tipo>/<descripcion> + worktree
            └─> security: preflight
                 └─> developer: implementa
                      └─> tests
                           └─> reviewer: informe en reports/
                                └─> Pull Request
                                     └─> APROBACIÓN HUMANA  ← siempre
```

Los estados están modelados en `Task.status`
(`pending → running → awaiting_approval → completed | failed`).

`awaiting_approval` es un estado terminal para el agente: **ningún agente puede
sacar una tarea de ahí**. Solo una persona lo hace, fusionando el PR.

## Selección de proveedor

Todos los proveedores cumplen el mismo puerto `LLMProvider`, así que el rol
determina el proveedor por configuración, no por código. Esto permite asignar
modelos distintos a roles distintos (p. ej. uno más capaz para revisión) y
cambiar de proveedor sin tocar los casos de uso.

## De dónde salen los datos de proyecto

Todo lo que un agente necesita saber de un proyecto —ruta, rama base, comandos
permitidos, capacidades— sale del catálogo, nunca de suposiciones ni de rutas
codificadas. Ver [ADR 0006](adr/0006-project-manager.md).

Consecuencia práctica: **un agente no puede ejecutar pruebas en el ERP**, porque
el ERP no tiene suite de pruebas y el catálogo no declara la capacidad
`run_tests`. El flujo obligatorio de `AGENTS.md` exige ejecutar pruebas antes
del informe, así que hasta que el ERP tenga pruebas ese paso quedará
documentado como no realizable, no simulado.

`preferred_agents` declara por proyecto el modelo del developer (y qa) para el
Claude Code Adapter. **No es solo metadato**: es lo que el pipeline lanza de
verdad (ver "De dónde sale el modelo de cada rol", más arriba).

## Acceso a la API

Planificar exige el permiso `create:plan`, es decir, rol `operator` o `admin`.
Un `viewer` puede consultar proyectos y estado, pero no lanzar planificaciones.

Cuando exista la ejecución de agentes, cada agente necesitará su propia
identidad —una API key con rol `operator`, no `admin`— para que sus acciones
queden atribuidas en los logs y se puedan revocar por separado. Ver
[ADR 0005](adr/0005-autenticacion-api-keys.md).

## Límites (no negociables)

- Ningún agente accede a producción.
- Ningún agente hace merge, push a `main` ni despliega.
- Ningún agente ve secretos reales; las credenciales se inyectan por entorno en
  el proceso que llama a la API del proveedor, nunca en los prompts.
- Todo lo que hace un agente queda en un informe en `reports/`.
