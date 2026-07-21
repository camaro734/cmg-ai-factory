# ADR 0013 — Agentes de rol sobre LLM y convivencia con el planner determinista

- Estado: aceptada
- Fecha: 2026-07-21
- Revisita: [ADR 0004](0004-orchestrator-determinista.md) (planner determinista),
  [ADR 0010](0010-claude-code-adapter.md) (Claude Code Adapter)

## Contexto

Hasta ahora la fábrica tenía un planner **determinista y sin LLM** (ADR 0004) y
un Claude Code Adapter que ejecuta al `developer` dentro de un workspace aislado
(ADR 0010). Los agentes de rol (CTO, seguridad, revisor) estaban solo diseñados
en `docs/AGENTS_DESIGN.md`: existían como `agents/<rol>/agent.yaml` declarativos,
sin implementación.

Este ADR implementa tres de ellos **sobre LLM** —CTO, seguridad y revisor— sin
tocar el planner determinista ni ningún puerto existente.

## Decisión

### Un puerto nuevo, tipado, de solo lectura

`domain/ports/role_agent.py` (nuevo; ningún puerto existente cambia). Un agente
de rol recibe un `RoleAgentContext` (petición, proyecto opcional, diff opcional,
verificaciones opcionales) y devuelve un resultado **tipado según su rol**:

- **CTO** → `TaskBreakdown`: descompone una petición ambigua en `ProposedTask`
  concretas (proyecto, tipo, riesgo estimado, descripción accionable).
- **Seguridad** → `SecurityVerdict`: `approve` / `veto` con hallazgos tipados
  (`SecurityFindingKind`). Un veto es **vinculante** y no puede emitirse sin al
  menos un hallazgo que lo justifique.
- **Revisor** → `ReviewReport`: el informe markdown para `reports/`.

Nada de texto libre como contrato entre fases: lo que entra y lo que sale son
dataclasses congeladas. El markdown del revisor es la única cadena, y es el
**artefacto** que produce, no un contrato entre fases.

### Restricción dura: un agente de rol no provoca efectos

Un agente de rol **solo lee su contexto y devuelve datos**. No modifica ficheros
ni ejecuta comandos; su única ventana al mundo es un `LLMProvider`, que tampoco
toca el disco. Quien escribe código es el `developer` vía el Claude Code Adapter
(ADR 0010), que **no** es un agente de rol. Un test estructural
(`test_role_agents_no_side_effects.py`) rompe la suite si un agente de rol importa
subprocess, un ejecutor, git o una herramienta de escritura de ficheros — al
estilo de las allowlists de `test_execution_no_side_effects.py`.

### Carga declarativa y prompts versionados

`infrastructure/config_files/yaml_agent_catalog.py` lee cada
`agents/<rol>/agent.yaml`, lo valida ruidosamente (rol, proveedor, modelo,
capacidades, restricciones y **modo de ejecución**) y falla al arrancar ante un
yaml inválido, igual que el catálogo de proyectos. Los prompts de sistema viven
en `agents/<rol>/prompt.md`, versionados y cargados desde disco, **nunca**
incrustados en Python.

Cada agente declara su `execution`:

- `llm_provider` — habla con un `LLMProvider`. Se construye con el
  `ProviderResolver` (mismo proxy perezoso: activar o rotar una clave desde el
  panel surte efecto sin reiniciar) y **exige** un `prompt.md`. Son CTO,
  seguridad y revisor.
- `claude_code_adapter` — **escribe código**; su ejecución real es el Claude Code
  Adapter, no un `LLMProvider`. Son `developer` y `qa`. Su entrada en el catálogo
  es declarativa-informativa y **no** tiene `prompt.md`: su prompt lo **compone el
  servidor** con datos ya verificados (`domain/services/agent_prompt`, ADR 0010),
  con las vallas de seguridad y la descripción delimitada. Un `prompt.md` suelto
  rompería esa garantía, así que a propósito no existe.

### El CTO valida su salida, y falla tipado

El CTO es el único cuyo contrato de salida se valida con **pydantic**. Si el JSON
no valida, se reintenta **una** vez; si el segundo intento tampoco valida, se
lanza `RoleAgentError` y **nunca** se acepta una salida no validada. Seguridad y
revisor **fallan cerrado**: una respuesta ilegible es un error tipado, jamás un
`approve` ni un informe por defecto.

### Convivencia con el planner determinista

**El planner determinista NO se elimina.** Sigue clasificando cada petición sin
LLM (ADR 0004). El CTO se invoca **solo** cuando el planner clasifica la petición
como ambigua —y por esa razón elige el rol CTO (`planning_rules._select_agent`)—.
Y su salida **no se ejecuta a ciegas**: cada `ProposedTask` que produce vuelve a
pasar por el mismo `PlanWorkRequest` y las mismas `planning_rules` que cualquier
otra petición (`application/use_cases/decompose_ambiguous_request.py`).

Consecuencia práctica: el `estimated_risk` del CTO es **informativo**. El riesgo
vinculante, el agente y la necesidad de aprobación los sigue fijando el planner
determinista al re-evaluar la descripción. El CTO propone; el planner tiene la
última palabra. Por eso `ProposedTask` no admite riesgo `blocked`: bloquear es
decisión del planner, no una etiqueta que el modelo pueda ponerse.

### Redacción antes de enviar

Todo diff que se envía a seguridad o al revisor se **redacta** y se recorta antes
(`output_safety`), como en la revisión de Pull Requests: la redacción conserva el
nombre de la clave y sustituye su valor, así que seguridad puede seguir señalando
"hay un secreto expuesto" sin que el valor real viaje al proveedor. El informe del
revisor también se redacta antes de convertirse en artefacto de `reports/`.

## Consecuencias

- La fábrica ya tiene tres agentes de rol reales que funcionan con el resolver,
  real o stub. Sin credencial, el proxy perezoso resuelve al stub, que falla
  ruidosamente en vez de fingir.
- El catálogo de agentes es el segundo lector de YAML autorizado, junto al de
  proyectos; la allowlist de `test_project_catalog.py` lo refleja con su motivo.
- Queda fuera de esta fase: el `qa` sobre LLM, el motor que orqueste el ciclo
  completo (CTO → seguridad → developer → verificaciones → revisor) y los
  endpoints HTTP que expongan estos agentes. El puerto y las implementaciones ya
  están; conectarlos al ciclo de vida es trabajo posterior.

## Actualización (jul-2026)

El primer endpoint HTTP de un agente de rol llegó con el **refinamiento de
peticiones** (PR #46): `POST /orchestrator/refine` expone al CTO como paso previo
y opcional al planner. Añade una segunda capacidad al CTO (`RequestRefiner.refine`,
junto a la descomposición), con el mismo patrón de validación pydantic + reintento
único, y respeta las restricciones de este ADR: solo lee su contexto, degrada al
stub sin credencial y nunca provoca efectos. Sigue pendiente el resto de lo que
esta fase dejó fuera.
