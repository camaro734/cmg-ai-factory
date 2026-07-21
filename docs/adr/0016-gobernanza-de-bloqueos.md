# ADR 0016 — Gobernanza de bloqueos: secretos, desbloqueo por admin y resolución asistida

- Estado: aceptada
- Fecha: 2026-07-21
- Revisita: [ADR 0004](0004-orchestrator-determinista.md) (planner determinista),
  [ADR 0008](0008-execution-engine.md) (motor de ejecuciones),
  [ADR 0013](0013-agentes-de-rol-sobre-llm.md) (agentes de rol),
  [ADR 0012](0012-persistencia-postgres.md) (persistencia)

## Contexto

El planner determinista (ADR 0004) clasificaba como **bloqueado** cualquier plan
que mezclara un verbo peligroso con un objeto sensible, sin distinguir dos cosas
muy distintas cuando el objeto es una credencial:

- **modificar** un secreto (crearlo, cambiarlo, exponerlo, borrarlo) — un bloqueo
  justificado; y
- **referenciar** un secreto existente como fuente de configuración ("las
  credenciales se obtienen del cofre del panel") — una tarea legítima y común.

Además, un plan bloqueado **no tenía ninguna salida desde la interfaz**: la
persona veía un cartel de "bloqueado" y nada más. El producto es para un
administrador **sin conocimientos de código**, que debe poder entender por qué se
bloqueó y resolverlo desde la UI, sin abrir un terminal ni editar la petición a
ciegas.

Este ADR refina la política y añade una **gobernanza de bloqueos**: categorías de
bloqueo, desbloqueo por administrador para casos frontera, y una **resolución
asistida** en la que el agente de seguridad propone opciones concretas antes de
molestar al humano. Todo queda auditado.

## 1. La política: secretos, categoría (a) vs (b)

Sobre credenciales/secretos, el planner distingue por **cercanía** entre el verbo
y el objeto (no por mera coaparición en el texto, que producía falsos bloqueos):

- **(a) Mutación de un secreto → BLOQUEADO sin excepción.** Un verbo de
  crear/modificar/exponer/borrar a pocas palabras de una credencial: "crea una
  credencial", "rota los secretos", "expón las claves en el log", "borra el
  token". `block_category = secret_mutation`. **No se desbloquea jamás.**
- **(b) Referencia a un secreto existente como configuración → riesgo ALTO,
  aprobable.** Mencionar credenciales/el cofre sin mutarlas: "las credenciales se
  obtienen del cofre del panel", "lee la api key del cofre en vez de tenerla en
  el código". Es un tema sensible: exige aprobación humana, pero se ejecuta por la
  vía normal.

La cercanía distingue "rota **las credenciales**" (mutación) de "crea un endpoint
que lee **las credenciales** del cofre" (el verbo actúa sobre el endpoint, no
sobre el secreto). Una negación sobre el verbo ("para **no exponer** las
credenciales") no dispara el bloqueo, igual que en el resto del clasificador.

Verbos ambiguos como "configurar" **no** cuentan como mutación: "configura el
agente para usar las credenciales del cofre" es referencia (b), no mutación.

Los demás bloqueos del ADR 0004 se mantienen y reciben `block_category =
frontier`: destrucción de datos/sistemas sensibles y acceso directo a producción.
Son **casos frontera**: pueden ser un falso positivo que un administrador
resuelva.

### Punto 3 — todo plan dice qué regla lo clasificó

Todo plan expone `classification_rule`, el nombre de la regla en lenguaje claro
("Secretos: la tarea crea, modifica, expone o borra credenciales", "Tema
sensible: exige aprobación humana", "Tarea rutinaria sobre código o
documentación"…). Es vocabulario cerrado, nunca la petición del usuario: seguro
de mostrar y de auditar. La persona sabe **siempre** por qué su plan quedó así.

## 2. Desbloqueo por administrador (casos frontera)

Un plan bloqueado muestra el motivo concreto en lenguaje claro. Si el usuario es
**administrador** (permiso `unblock:plan`), puede desbloquear un bloqueo de
categoría **frontera** con:

1. **Justificación escrita obligatoria** (no vacía).
2. **Confirmación de alto riesgo** (la misma frase literal que aprueba cualquier
   tarea de riesgo alto).
3. **Registro completo en el audit log** de gobernanza.

El desbloqueo NO burla al clasificador por decreto: replanifica con
`assess(..., unblocked=True)`, que degrada un bloqueo **frontera** a riesgo alto
(con las medidas reforzadas) y **deja intacto** un bloqueo de **mutación de
secretos**. La categoría (a) no ofrece este flujo jamás, en ninguna capa.

Para que el motor no vuelva a bloquear la ejecución al recalcular el plan (ADR
0008), la decisión de desbloqueo viaja como un dato de primera clase: la
ejecución nace con `unblocked=True`, y el pipeline reconstruye la `WorkRequest`
con esa marca. Nadie fuera del caso de uso de desbloqueo —con permiso de
administrador— puede activarla: no es un campo que el cliente controle.

## 2.bis Resolución asistida de bloqueos

Cuando un plan resulta bloqueado, **la fábrica trabaja antes de molestar al
humano**. El agente de seguridad (ADR 0013) analiza la petición bloqueada y
devuelve un resultado tipado (`BlockResolution`):

- **(a)** el motivo del bloqueo en **lenguaje de negocio**; y
- **(b)** entre 1 y 3 **opciones de resolución**, cada una con: título corto, qué
  implica, su nivel de riesgo, y la acción ejecutable. Tipos:
  - `unblock_as_is` — la petición es segura (solo referencia, no muta secretos):
    desbloquear con la justificación ya redactada.
  - `reformulate` — una versión modificada que logra el mismo objetivo sin pisar
    la política: replanificar automáticamente con esa reformulación.
  - `split` — dividir en una parte ejecutable ahora y otra que requiere decisión
    aparte: planificar la parte segura y documentar la pendiente.
  - `keep_blocked` — la tarea realmente pide crear/modificar/exponer secretos: sin
    acción ejecutable, con explicación de qué tendría que cambiar para ser viable.

- **(c)** La UI presenta el motivo + las opciones como tarjetas seleccionables. El
  admin elige una y confirma; la confirmación de alto riesgo aplica **solo** a
  `unblock_as_is`. La opción elegida se ejecuta sola: desbloqueo, replanificación
  o troceo, sin más pasos manuales.
- **(d)** Todo queda en el audit log: motivo, opciones ofrecidas, cuál eligió el
  humano y qué se ejecutó.

**Restricción innegociable (categoría a):** un bloqueo de `secret_mutation` solo
puede ofrecer `reformulate`, `split` o `keep_blocked` — **nunca**
`unblock_as_is`. Esto lo **impone el dominio de forma determinista** al recibir la
respuesta del agente: si el modelo propusiera un `unblock_as_is` para una mutación
de secretos, se descarta. La seguridad no depende del buen juicio del LLM.

El agente de seguridad **no gana capacidades** por participar: solo lee la
petición y devuelve datos tipados, como en el ADR 0013. No ejecuta nada; quien
ejecuta la opción elegida es un caso de uso determinista.

## Persistencia y auditoría

Un **audit log de gobernanza** nuevo, seleccionable por `AFA_DATABASE_URL` (JSON
o PostgreSQL, ADR 0012), con el mismo criterio que el audit log de proveedores de
IA: registra **quién** hizo **qué** y **cuándo**, con un vocabulario cerrado de
acciones (`resolution_offered`, `unblocked`, `reformulated`, `split`,
`kept_blocked`) y un `outcome` no sensible. **Nunca** guarda la petición del
usuario, el prompt, ni el valor de un secreto: solo digests y datos de vocabulario
cerrado, fieles al resto de la plataforma.

## Puertos y compatibilidad

- `ExecutionPlan` crece con `classification_rule` y `block_category` (con valor por
  defecto): un registro anterior se lee sin cambios. La huella del plan no cambia
  de receta.
- `assess` y `PlanWorkRequest.execute` ganan un `unblocked` de solo palabra clave,
  por defecto `False`.
- `ExecutionRecord` gana `unblocked: bool = False`, persistido en JSON y Postgres
  (columna nueva por migración). El pipeline lo lee para no re-bloquear.
- Se añade el permiso `unblock:plan` (solo administrador) y una capacidad nueva de
  agente de rol (`BlockResolver`), sin tocar los puertos existentes.

## Consecuencias

**A favor**: la referencia a un secreto deja de bloquearse por una palabra
suelta; la mutación de secretos se bloquea de forma más precisa; un plan bloqueado
deja de ser un callejón sin salida para un admin sin código; la fábrica propone la
salida en vez de exigir que el humano la adivine; y la categoría (a) queda
protegida por el dominio, no por el juicio de un modelo. Todo con auditoría
completa.

**En contra**: más superficie (un permiso, una capacidad de agente, un audit log,
una columna); el desbloqueo introduce una vía —estrecha, auditada y solo para
admin— por la que una tarea antes bloqueada llega a ejecutarse; y la resolución
asistida depende de que el proveedor del agente de seguridad esté configurado
(sin él, el admin sigue teniendo el desbloqueo manual del punto 2). Son
consecuencias buscadas.
