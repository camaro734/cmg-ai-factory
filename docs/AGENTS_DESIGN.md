# Diseño multi-agente

> Documento de diseño. **Nada de esto está implementado todavía.**

## Modelo

Un **agente** es la combinación de un rol, un proveedor de LLM y un conjunto de
capacidades. Se declara en `agents/<rol>/agent.yaml` — de forma declarativa, para
que añadir o auditar un agente no requiera tocar código.

## Roles previstos

| Rol | Cometido | Escribe código |
|---|---|---|
| `cto` | Descompone la petición, decide alcance y prioridades. | No |
| `security` | Ejecuta el preflight, revisa el diff en busca de riesgos. | No |
| `developer` | Implementa el cambio en un worktree aislado. | Sí |
| `reviewer` | Revisa el diff y redacta el informe. | No |
| `qa` | Escribe y ejecuta pruebas, vigila la cobertura. | Solo tests |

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
