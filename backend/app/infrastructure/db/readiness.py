"""Comprobación de que la base de datos está lista antes de servir (ADR 0012).

Un despliegue con `persistence=postgres` puede arrancar contra una base de datos
inalcanzable, con credenciales que no coinciden en `AFA_DATABASE_URL`, o sin el
esquema aplicado (nadie corrió `alembic upgrade head`). Sin esta comprobación la
aplicación arranca "correctamente" —`aplicacion_iniciada` en el log, startup
completo— y cada petición que lee de un registro Postgres devuelve un 500 opaco:
el operador ve "Error interno del servidor." en la API y nada que explique la
causa. El motor es perezoso, así que el primer síntoma llega en tiempo de
petición, no de arranque.

Aquí se falla PRONTO y CLARO: al arrancar se verifica que la conexión funciona y
que las tablas existen. Si algo falta, el proceso no llega a servir ninguna
petición y el log dice exactamente qué arreglar —las credenciales de
`AFA_DATABASE_URL` o `alembic upgrade head`— en vez de un 500 por petición.

Qué NO comprueba: columnas, tipos ni versión de migración. Solo presencia de
conexión y de tablas, que son las dos formas en que este despliegue ha fallado.
La deriva fina de esquema la cubren las migraciones, no un arranque.
"""

from __future__ import annotations

from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import get_logger

logger = get_logger(__name__)


class DatabaseNotReadyError(RuntimeError):
    """La base de datos no está lista para servir: no conecta o falta el esquema.

    Se levanta al arrancar (no en una petición): aborta el arranque a propósito,
    porque servir 500 opacos es peor que no arrancar.
    """


def verify_database_ready(engine: Engine, required_tables: frozenset[str]) -> None:
    """Falla si la base de datos no conecta o le faltan tablas requeridas.

    Se llama una sola vez al arrancar (ADR 0012), solo con backend Postgres. No
    lee ningún dato de negocio: abre una conexión (`SELECT 1`) y compara los
    nombres de tabla con los que el esquema debería tener. Levantar aquí aborta
    el arranque, que es justo lo que se quiere.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            existing = set(inspect(conn).get_table_names())
    except SQLAlchemyError as exc:
        # Conexión rechazada, credenciales que no coinciden, host caído...: el
        # detalle técnico va al log; el mensaje del error apunta a la causa
        # accionable sin filtrar la URL (lleva la contraseña embebida).
        logger.error("base_de_datos_inalcanzable", error=type(exc).__name__)
        raise DatabaseNotReadyError(
            "No se puede conectar a la base de datos declarada en AFA_DATABASE_URL. "
            "Comprueba que PostgreSQL esté en marcha y que host, puerto, usuario y "
            "contraseña de la URL sean correctos."
        ) from exc

    missing = required_tables - existing
    if missing:
        logger.error("esquema_de_base_de_datos_incompleto", faltan=sorted(missing))
        raise DatabaseNotReadyError(
            "Faltan tablas en la base de datos: "
            f"{', '.join(sorted(missing))}. ¿Aplicaste el esquema? Ejecuta "
            "`uv run alembic upgrade head` antes de arrancar con persistencia Postgres."
        )

    logger.info("base_de_datos_lista", tablas=len(existing))
