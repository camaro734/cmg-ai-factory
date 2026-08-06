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

Además de conexión y tablas, se compara la **revisión de Alembic** de la base
de datos con la cabeza de `alembic/versions` del checkout: una migración sin
aplicar tras un cambio de rama a mano no rompe en la primera consulta con un
`UndefinedColumn` críptico, sino aquí, con el comando exacto que falta. Es la
lección de la incidencia del 2026-08-06: el checkout traía la migración del
rol Investigador, nadie la aplicó, y el backend entró en bucle de arranque.

Qué NO comprueba: columnas ni tipos. La deriva fina de esquema la cubren las
migraciones, no un arranque.
"""

from __future__ import annotations

from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import get_logger

logger = get_logger(__name__)


class DatabaseNotReadyError(RuntimeError):
    """La base de datos no está lista para servir: no conecta o falta el esquema.

    Se levanta al arrancar (no en una petición): aborta el arranque a propósito,
    porque servir 500 opacos es peor que no arrancar.
    """


def local_migration_heads(alembic_dir: Path) -> frozenset[str]:
    """Las revisiones cabeza declaradas en `alembic/versions` del checkout."""
    return frozenset(ScriptDirectory(str(alembic_dir)).get_heads())


def verify_database_ready(
    engine: Engine,
    required_tables: frozenset[str],
    *,
    expected_heads: frozenset[str] = frozenset(),
) -> None:
    """Falla si la base de datos no conecta, faltan tablas o hay migraciones
    sin aplicar.

    Se llama una sola vez al arrancar (ADR 0012), solo con backend Postgres. No
    lee ningún dato de negocio: abre una conexión (`SELECT 1`), compara los
    nombres de tabla con los que el esquema debería tener y, si se aportan
    `expected_heads` (las cabezas de `alembic/versions` del checkout), las
    compara con la revisión aplicada en `alembic_version`. Levantar aquí aborta
    el arranque, que es justo lo que se quiere.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            existing = set(inspect(conn).get_table_names())
            applied: set[str] = set()
            if expected_heads and "alembic_version" in existing:
                filas = conn.execute(text("SELECT version_num FROM alembic_version"))
                applied = {fila[0] for fila in filas}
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

    if expected_heads and applied != expected_heads:
        # Las revisiones son identificadores de fichero, no datos sensibles:
        # nombrarlas orienta ("¿de qué rama viene esto?") sin filtrar nada.
        logger.error(
            "migraciones_sin_aplicar",
            aplicadas=sorted(applied),
            esperadas=sorted(expected_heads),
        )
        raise DatabaseNotReadyError(
            "La base de datos no está en la revisión de migraciones de este "
            f"checkout (aplicadas: {', '.join(sorted(applied)) or 'ninguna'}; "
            f"esperadas: {', '.join(sorted(expected_heads))}). Ejecuta "
            "`uv run alembic upgrade head` antes de arrancar. Suele pasar tras "
            "cambiar de rama o mergear a mano sin aplicar las migraciones."
        )

    logger.info("base_de_datos_lista", tablas=len(existing))
