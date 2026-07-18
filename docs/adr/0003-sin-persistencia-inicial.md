# ADR 0003 — Sin persistencia en el scaffold inicial

- Estado: aceptada
- Fecha: 2026-07-18

## Contexto

El scaffold no tiene ninguna funcionalidad que necesite guardar estado. Los
únicos datos son el catálogo de proyectos, que ya vive en `config/projects.yaml`
y se versiona en Git.

## Decisión

No añadir SQLAlchemy, Alembic ni driver de base de datos al backend. El puerto
`TaskRepository` queda definido en el dominio, sin implementación.

PostgreSQL **sí** se incluye en `docker-compose.yml`, provisionado para el
trabajo futuro, pero el backend no se conecta a él.

Igualmente se descarta Redis: se añadirá cuando existan colas, workers o tareas
asíncronas reales.

## Consecuencias

- El backend arranca en un segundo y las pruebas no necesitan base de datos.
- Ninguna dependencia sin usar que mantener o parchear por seguridad.
- Cuando llegue la persistencia habrá que escribir el adaptador y las
  migraciones desde cero — pero el puerto ya fija su forma.
- Un servicio `postgres` en marcha sin que nadie lo use puede confundir; queda
  documentado en el propio compose.
