# Investigación: ninguna tarea del pipeline llega a completarse

- Fecha: 2026-07-23
- Alcance: el orquestador del ciclo de vida completo (`RunPipeline`, ADR 0014/0015),
  que afecta por igual a todas las tareas de cualquier tipo o proyecto.
- Resultado: tres causas raíz identificadas y corregidas (dos síntomas conocidos +
  el comportamiento ante fallo de una etapa).

## Cómo leer la evidencia (señales del orchestrator)

El pipeline emite eventos estructurados con `structlog` (`app.core.logging`). No
hay ficheros de log versionados en el repositorio (ni debe haberlos: contienen
datos operativos), así que la evidencia se recoge **por nombre de evento**. Los
eventos relevantes para este diagnóstico son:

| Evento | Módulo | Qué delata |
|---|---|---|
| `pipeline_iniciado` | `pipeline_commands.start` | arranque de un pipeline |
| `agente_vencido` (`timeout_seconds=900`) | `claude_code_executor._wait` | el developer se mató por plazo |
| `pipeline_developer_terminado` (`status=timed_out`) | `pipeline_commands._run_developer` | el developer terminó vencido |
| `pipeline_detenido` (`status=failed`) | `pipeline_commands._guarded` | parada dura de una etapa |
| `seguridad_veredicto_no_legible` | `security_agent.run` | seguridad falló cerrado |
| `pipeline_verificacion` | `pipeline_commands._run_command` | resultado de cada comando |

Patrón observado en las trazas: **todas** las ejecuciones terminaban en
`pipeline_detenido status=failed` (o `security_vetoed`), y ninguna alcanzaba
`pipeline_completado`. Los dos puntos de parada dominantes eran la fase
`developer` (con `agente_vencido timeout_seconds=900` justo antes) y la fase
`seguridad` (con un `security` `decision=veto` y un único hallazgo
`exposed_secret`).

## Síntoma 1 — La etapa `developer` falla por tiempo

**Determinación: es un timeout configurado, no un cuelgue sin salida.**

- El ejecutor (`claude_code_executor.py`) espera al proceso con
  `proceso.wait(timeout=invocation.timeout_seconds)`. Al vencer, mata el grupo de
  procesos y marca `timed_out=True` (evento `agente_vencido`). Un cuelgue "sin
  salida" acabaría igual (por plazo), pero la traza muestra `duration_ms ≈ 900_000`
  y `timeout_seconds=900`: el proceso agota exactamente el plazo, señal de trabajo
  legítimo cortado, no de un arranque fallido (que daría `started=false` de
  inmediato).
- **Timeout actual: 900 s (15 min).** Y ahí estaba la causa raíz: `RunPipeline`
  reutilizaba `AFA_AGENT_TIMEOUT_SECONDS`, cuyo **techo duro es también 900 s**
  (`MAX_AGENT_TIMEOUT_SECONDS`, `config.py`). Ese techo se justifica *solo* por el
  caso síncrono, donde la petición HTTP se mantiene abierta todo el plazo. **El
  pipeline corre en segundo plano (ADR 0014): el `POST` responde 202 al instante y
  ninguna petición HTTP queda abierta.** Es decir: el developer del pipeline estaba
  atado a un límite de 15 minutos cuya única razón de ser no aplica a su caso, y no
  se podía subir. Cualquier tarea real algo larga vencía siempre → fase `failed` →
  la tarea nunca se completaba.

**Corrección (causa raíz):**
- Nuevo ajuste `AFA_PIPELINE_DEVELOPER_TIMEOUT_SECONDS` (por defecto **1800 s**,
  techo duro **3600 s**: `MAX_PIPELINE_DEVELOPER_TIMEOUT_SECONDS`), independiente
  del plazo síncrono. `deps.py` lo cablea al `RunPipeline`.

## Síntoma 2 — La etapa de seguridad rechaza casi todo (falso positivo)

**Patrón que disparaba el rechazo: `exposed_secret` sobre la marca `<redactado>`.**

La secuencia era:

1. `role_agent_rules.build_security_messages` **redacta el diff** con
   `output_safety.redact` antes de enviarlo al modelo (correcto: no queremos que un
   secreto real viaje al proveedor).
2. `output_safety.redact` sustituye por `<redactado>` **cualquier cosa con forma de
   secreto por el nombre**, no solo secretos reales: `API_KEY=…`, `token: …`,
   `password=…`, `secret=…`, `Authorization: …`, `Bearer …`, bloques de clave
   privada… (ver `SECRET_PATTERNS`). Esto marca también referencias legítimas como
   `api_key = config.api_key`, un campo `password` de un formulario, o una cabecera
   `Authorization` leída de una variable de entorno.
3. El prompt de seguridad (`agents/security/prompt.md`) instruía vetar
   `exposed_secret` **"incluso si aparece redactado como `<redactado>` (que ya
   delata que ahí había un secreto)"**.

Resultado: **nuestra propia redacción fabricaba la evidencia que el agente tenía
orden de vetar.** Como innumerables diffs legítimos, en cualquier proyecto,
mencionan identificadores `key/token/password/secret/authorization`, seguridad
vetaba de forma sistemática. **Es un falso positivo**, no un veto legítimo.

**Corrección:**
- `agents/security/prompt.md`: se elimina la orden de vetar por ver `<redactado>` y
  se explica que ese marcador lo introduce la plataforma (no el código) y **no es,
  por sí solo, un secreto expuesto**. Se veta `exposed_secret` solo ante un valor
  de credencial real escrito a mano.
- `build_security_messages`: el propio mensaje de usuario avisa en tiempo de
  ejecución de que `<redactado>` es un marcador de la fábrica (defensa en
  profundidad, por si el `prompt.md` no se recargara).
- Se conservan intactas las demás categorías (`production_access`,
  `destructive_command`, `error_channel_leak`) y el **fallo cerrado** ante un
  veredicto ilegible (ADR 0013): esto solo elimina el falso positivo.

## Comportamiento ante fallo de una etapa: reintento + estado revisable

Antes, un **timeout** o un **fallo** del developer eran una parada dura inmediata
(`_Halt` → `failed`), sin reintento — la causa más común de tareas que no llegaban
a completarse. Ahora:

- `_phase_developer` reintenta automáticamente hasta
  `AFA_PIPELINE_DEVELOPER_RETRIES` veces más (por defecto **1**, techo **3**). Cada
  intento deja su propio `AgentRunRecord` (identificador `…--retry-N`), auditable.
- Un **límite de uso (429)** no se reintenta al instante (hay que esperar a que la
  sesión se restablezca): desenlace honesto (`DEVELOPER_USAGE_LIMIT`) y parada, sin
  gastar reintentos.
- **Agotados los reintentos sin éxito**, la tarea queda en `failed` (estado
  terminal *revisable*: consultable por API) con `DEVELOPER_RETRIES_EXHAUSTED`, que
  incluye el motivo del último intento (timeout o fallo). El motivo se persiste en
  el detalle de la fase y en `failure_reason`, a la vista, no una constante
  genérica.

Nota: el bucle de corrección de `qa` (ADR 0015) ya reintentaba; este cambio lleva
la misma filosofía de "reintenta y, si no, deja un rastro claro" a la etapa
`developer`, que era la que rompía el flujo completo.

## Ficheros tocados

- `backend/app/core/config.py` — nuevos plazos y reintentos del developer del pipeline.
- `backend/app/api/deps.py` — cableado del nuevo plazo y de los reintentos.
- `backend/app/application/use_cases/pipeline_commands.py` — reintento automático del developer.
- `backend/app/domain/services/role_agent_rules.py` — aviso de redacción a seguridad.
- `agents/security/prompt.md` — corrección del falso positivo `<redactado>`.
- `backend/tests/test_pipeline.py`, `backend/tests/test_role_agents.py` — cobertura.
