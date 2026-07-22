# ADR 0017 — Aprobación de un clic y autodespliegue

- Estado: aceptada
- Fecha: 2026-07-22
- Revisita: [ADR 0014](0014-pipeline.md) (pipeline), [ADR 0015](0015-bucle-de-correccion.md)
  (corrección), [ADR 0011](0011-entrega-pull-request.md) (entrega),
  [ADR 0016](0016-gobernanza-de-bloqueos.md) (auditoría de gobernanza),
  [ADR 0008](0008-execution-engine.md) (motor de ejecuciones)

## Contexto

El producto es para un administrador **sin conocimientos de código**. Hasta aquí,
cuando el pipeline terminaba en `awaiting_approval` con un Pull Request abierto, la
persona tenía que salir de la aplicación, entrar en GitHub, entender un diff y
fusionar a mano; y después, para que el cambio llegara a producción, alguien tenía
que desplegar por SSH. Dos saltos fuera de la fábrica, ambos exigiendo saber de
código y de servidores.

El objetivo de este ADR: **desde que se aprueba un plan hasta que el cambio está
en producción, la única intervención humana es UN clic leyendo el informe del
revisor.** Ni un diff, ni un terminal.

Son dos bloques:

- **B) Aprobación de un clic**: la UI enseña el informe del revisor (prosa, no
  diff) y dos botones. Aprobar = la fábrica fusiona el Pull Request. Rechazar =
  cierra el Pull Request con el motivo.
- **C) Autodespliegue**: tras fusionar un cambio de la **propia fábrica**, un
  runner despliega `main` a producción, con reversión automática si algo va mal.

## Por qué se mantiene EXACTAMENTE una aprobación humana

`AGENTS.md` fijó desde el principio que **ningún agente fusiona, hace push a
`main` ni despliega**, y que el humano es el único que cierra el círculo. Este ADR
**no** rompe ese límite: lo mueve al sitio correcto y lo reduce a un solo acto.

- La fábrica **no decide** fusionar: ejecuta el clic de una persona. La fusión y
  el cierre solo ocurren a través de `ApproveDelivery`/`RejectDelivery`, que
  arrancan **exclusivamente** desde una acción de administrador autenticada. No
  hay ninguna ruta por la que un agente, el pipeline o un temporizador fusione.
- El autodespliegue **no** es una segunda aprobación: es la **consecuencia
  mecánica** de la primera. Aprobar un cambio de la fábrica *es* decir "quiero
  esto en producción". Pedir un segundo clic para desplegar lo que se acaba de
  aprobar sería ceremonia sin decisión.
- Todo lo demás entre esos dos extremos —planificar, preparar, developer,
  seguridad, verificaciones, qa, corrección, revisor, abrir el Pull Request— ya
  es automático (ADR 0014, 0015). El único juicio que queda para una persona es
  el que un modelo no debe tomar solo: **¿esto sale a producción?** Y se toma
  leyendo prosa, no código.

Por eso la máquina de estados gana una salida de `awaiting_approval` —hacia
`merged`/`deploying` (aprobar) o `rejected` (rechazar)— pero **solo** la cruza un
administrador. `awaiting_approval` deja de ser terminal para la máquina; sigue
siéndolo para todo lo que no sea esa persona.

## B) Aprobación de un clic

`GET .../pipeline` ya trae el informe del revisor (`report.markdown`, ya
redactado, ADR 0014) y el Pull Request. La UI lo enseña en primer plano y ofrece:

- **Aprobar y publicar** → `POST /executions/{id}/approve-delivery`. Fusiona el
  Pull Request con `gh pr merge` (método configurable, `AFA_DELIVERY_MERGE_METHOD`,
  por defecto `merge`, la convención de este repo). Si el proyecto es la fábrica,
  encadena el bloque C.
- **Rechazar con motivo** → `POST /executions/{id}/reject-delivery`. Cierra el
  Pull Request con el motivo como comentario (`gh pr comment` + `gh pr close`) y
  marca la ejecución `rejected`.

Ambas exigen rol de administrador (permiso `run:delivery`, ADR 0011) y quedan en
el **audit log de gobernanza** (ADR 0016), con acciones nuevas `delivery_approved`
/ `delivery_rejected` / `deploy_started`. El `GitProvider` gana `merge_pull_request`
y `close_pull_request`; el ADR 0011 decía que el puerto "no expone merge" — este
ADR lo revisa, porque ahora existe la aprobación humana que lo autoriza.

## C) Autodespliegue (self-deploy de la fábrica)

Un `DeployRun` con fases, en orden:

```
drenar → pull → dependencias → migraciones → build del frontend → reinicio → healthcheck
                                    ↑ solo si el diff las toca ↑
```

- **Drenar**: no se despliega con un pipeline en vuelo. El runner espera (con un
  máximo de intentos) a que no quede ninguno `running`; agotado el drenaje, no
  despliega y no toca nada.
- **pull**: `git fetch` + `git merge --ff-only origin/main`. Antes, guarda el
  commit actual para poder revertir.
- **dependencias / migraciones / frontend**: `uv sync`; `alembic upgrade head`
  **solo** si el diff tocó `backend/alembic/versions/`; `npm run build` **solo**
  si tocó `frontend/`.
- **reinicio**: reinicia `afa-backend` y `afa-frontend`.
- **healthcheck**: `/health` y `/api/v1/status` con reintentos.

**Reversión automática**: si el healthcheck no pasa, el runner hace
`git reset --hard` al commit anterior, reinicia y vuelve a comprobar. Si queda
sano, el despliegue termina `rolled_back`; si ni así responde, `failed` (exige
atención humana). **Nunca se deja el servicio caído**, y el log completo es visible
en la UI.

El despliegue es una **fase más visible** en la UI (su propio panel, con estado y
log) y también lo dispara un administrador a mano: **"Desplegar main ahora"**
(`POST /deploys`).

### Por qué corre fuera del backend

El despliegue reinicia `afa-backend`, y **un servicio no puede reiniciarse a sí
mismo desde dentro** sin matar el proceso que orquesta. Así que el backend no
despliega: crea el registro `running` y **arranca una unidad aparte**,
`afa-deploy.service` (oneshot), que ejecuta `python -m app.infrastructure.deploy.runner`.
Ese proceso sobrevive al reinicio del backend, hace todo el despliegue, y al
terminar escribe el estado final en la base de datos, que el backend (ya
reiniciado) lee para la UI. La orquestación (`SelfDeploy`) es Python puro con
puertos inyectados: se prueba entera con dobles, sin lanzar un solo proceso.

## Permisos: sudoers específico, no unidad como root

**Decisión: un drop-in de sudoers que permite a `aifactory` ejecutar EXACTAMENTE
dos cosas, y una unidad `afa-deploy.service` que corre como `aifactory`.**

```
aifactory ALL=(root) NOPASSWD: /usr/bin/systemctl start --no-block afa-deploy.service
aifactory ALL=(root) NOPASSWD: /usr/bin/systemctl restart afa-backend afa-frontend
```

Se evaluaron dos alternativas:

1. **Unidad de despliegue corriendo como root.** Rechazada: `uv sync`, `git pull`
   y `npm run build` crearían ficheros propiedad de root dentro del checkout que
   es de `aifactory`, envenenando las siguientes operaciones no privilegiadas; y
   daría a un paso de build acceso de root, superficie enorme.
2. **Sudo amplio (`aifactory ALL=(root) NOPASSWD: ALL`).** Rechazada por lo obvio:
   sería una escalada total disfrazada.

El sudoers elegido da el **mínimo privilegio**: `aifactory` corre todo el
despliegue **sin privilegio** (git/uv/alembic/npm como él mismo), y solo el
arranque de la unidad de despliegue y el reinicio de los dos servicios pasan por
`sudo`, con los comandos exactos fijados. La unidad corre como `aifactory`, así
que reiniciar `afa-backend` no crea ficheros de root ni concede nada extra. Las
instrucciones de servidor (unidad + sudoers) están en `infra/` y en el README.

## Puertos y compatibilidad

- `GitProvider` gana `merge_pull_request` y `close_pull_request` (revisando el ADR
  0011, con la justificación de arriba). El stub y los dobles de test los
  implementan.
- Puertos nuevos, sin tocar los existentes: `DeployRegistry` (JSON y Postgres,
  sexta… séptima tabla), `DeployCommandRunner`, `ServiceRestarter`, `HealthChecker`,
  `DeployTrigger`.
- `ExecutionStatus` suma `merged`, `rejected`, `deploying`, `deployed`,
  `deploy_failed`, con sus transiciones desde `awaiting_approval`/`deploying`. El
  test exhaustivo de transiciones se amplía; ninguna anterior cambia.
- `GovernanceAuditLog` suma tres acciones. El resto de su contrato es idéntico.

## Consecuencias

**A favor**: un humano sin código lleva un cambio de la fábrica a producción con
un clic leyendo prosa; el despliegue se revierte solo si falla y nunca deja el
servicio caído; el privilegio es mínimo y explícito; y sigue habiendo
**exactamente una** decisión humana, grabada en auditoría, en el sitio donde de
verdad hace falta.

**En contra**: la fábrica ahora fusiona y despliega —capacidades que antes no
tenía—, acotadas a que las dispare una persona; hay más estado (una tabla, cinco
estados de ejecución, una unidad de systemd, un sudoers); y una migración aplicada
que luego se revierte deja el esquema por delante del código revertido (nuestras
migraciones son aditivas y compatibles hacia atrás por convención, así que el
código anterior sigue funcionando; la reversión de esquema, si hiciera falta, la
decide una persona). Todas son consecuencias buscadas.
