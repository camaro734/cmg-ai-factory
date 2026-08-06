# Puesta en marcha del autodespliegue (ADR 0017)

Pasos **de servidor**, una sola vez, por un administrador con acceso `sudo`. La
plataforma no los ejecuta por sí misma (igual que la sesión de `gh` o la de Claude
Code): son la preparación fuera de la aplicación que le da el privilegio mínimo.

## 1. Unidad de despliegue

```bash
sudo cp /opt/cmg-ai-factory/platform/infra/afa-deploy.service /etc/systemd/system/afa-deploy.service
sudo systemctl daemon-reload
```

No se hace `enable`: la unidad solo se lanza bajo demanda (al aprobar un cambio de
la fábrica o con "Desplegar main ahora"). Ajusta en el fichero la ruta de `uv` y el
`PATH` (node/npm) si tu servidor difiere.

## 2. Sudoers de privilegio mínimo

```bash
sudo visudo -c -f /opt/cmg-ai-factory/platform/infra/afa-deploy.sudoers   # valida
sudo install -m 0440 /opt/cmg-ai-factory/platform/infra/afa-deploy.sudoers /etc/sudoers.d/afa-deploy
```

Concede a `aifactory` **solo** arrancar `afa-deploy.service` y reiniciar
`afa-backend`/`afa-frontend`. Nada más. Si cambias los nombres de unidad o la ruta
de `systemctl`, cámbialos aquí y en las variables `AFA_DEPLOY_*` de `infra/.env`.

## 3. Comprobación

```bash
# El runner debe poder arrancarse sin contraseña:
sudo -n systemctl start --no-block afa-deploy.service   # no debe pedir contraseña
sudo -n systemctl restart afa-backend afa-frontend      # ídem
```

Con esto, "Aprobar y publicar" sobre un cambio de la fábrica fusiona el Pull
Request y despliega solo; y "Desplegar main ahora" (admin) lanza un despliegue a
demanda. Si el healthcheck falla, el despliegue revierte al commit anterior y deja
el servicio en pie: el log completo queda en la UI.

## Notas

- El backend se conecta a un **PostgreSQL nativo** en `localhost` y las migraciones
  se aplican con `alembic upgrade head` en **todos** los despliegues (es
  idempotente; al día es un no-op). Antes solo corría si el diff traía
  migraciones nuevas, y ese hueco no cubría una migración ya presente en el
  checkout sin aplicar (incidencia del 2026-08-06). El arranque del backend
  comprueba además la revisión de Alembic y aborta con un mensaje accionable si
  falta alguna. Las migraciones son aditivas y compatibles hacia atrás por
  convención, para que una reversión de código no rompa un esquema ya migrado.
- El checkout de producción es `/opt/cmg-ai-factory/platform` (rama `main`). El
  despliegue hace `fetch` + `merge --ff-only origin/main`; una reversión es
  `git reset --hard` al commit anterior.
