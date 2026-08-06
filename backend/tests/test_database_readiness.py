"""La comprobación de arranque falla pronto y claro (ADR 0012).

Reproduce las dos formas en que el despliegue con `persistence=postgres` ha
fallado y ha servido 500 opacos por petición en vez de un error de arranque:

1. La base de datos no conecta (host caído, o la contraseña de `AFA_DATABASE_URL`
   no coincide con el rol). El síntoma real fue justamente este: la conexión ni
   siquiera llegaba a ejecutar la consulta.
2. El esquema no está aplicado (nadie corrió `alembic upgrade head`): la conexión
   funciona pero faltan las tablas.

Estos tests NO necesitan Docker: el fallo de conexión se provoca contra un puerto
sin nada escuchando, y el esquema se simula con SQLite (una conexión compartida),
así que corren siempre en `make check`, no solo cuando hay un Postgres a mano.
"""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import StaticPool

from app.infrastructure.db.readiness import (
    DatabaseNotReadyError,
    verify_database_ready,
)


def _sqlite_engine() -> Engine:
    """Un SQLite en memoria con una sola conexión compartida.

    `StaticPool` garantiza que la tabla creada en un test la vea después la
    comprobación: sin él, cada `connect()` abriría una base en memoria distinta.
    """
    return create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def test_ready_passes_when_connected_and_schema_present() -> None:
    engine = _sqlite_engine()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE executions (execution_id TEXT)"))
        conn.execute(text("CREATE TABLE workspaces (workspace_id TEXT)"))

    # No debe levantar: conecta y las tablas requeridas existen.
    verify_database_ready(engine, frozenset({"executions", "workspaces"}))


def test_raises_when_schema_missing() -> None:
    engine = _sqlite_engine()  # conecta, pero sin ninguna tabla

    with pytest.raises(DatabaseNotReadyError) as exc:
        verify_database_ready(engine, frozenset({"executions", "workspaces"}))

    mensaje = str(exc.value)
    # El mensaje nombra las tablas que faltan y cómo aplicarlas.
    assert "executions" in mensaje
    assert "workspaces" in mensaje
    assert "alembic upgrade head" in mensaje


def test_reports_only_the_missing_tables() -> None:
    engine = _sqlite_engine()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE executions (execution_id TEXT)"))

    with pytest.raises(DatabaseNotReadyError) as exc:
        verify_database_ready(engine, frozenset({"executions", "workspaces"}))

    mensaje = str(exc.value)
    assert "workspaces" in mensaje
    # `executions` sí existe, así que no debe aparecer como ausente.
    assert "executions" not in mensaje


def test_raises_when_database_unreachable() -> None:
    # Puerto 1: nada escucha ahí, la conexión se rechaza de inmediato. Reproduce
    # el fallo real (no se puede conectar) sin depender de un Postgres concreto.
    engine = create_engine(
        "postgresql+psycopg://nadie:secreto@127.0.0.1:1/inexistente",
        pool_pre_ping=True,
    )

    with pytest.raises(DatabaseNotReadyError) as exc:
        verify_database_ready(engine, frozenset({"executions"}))

    mensaje = str(exc.value)
    assert "AFA_DATABASE_URL" in mensaje
    # No se filtra la URL (lleva la contraseña embebida).
    assert "secreto" not in mensaje


# --- Revisión de migraciones (incidencia del 2026-08-06) ---------------------
#
# El checkout traía la migración del rol Investigador sin aplicar y el backend
# entró en bucle de arranque con un UndefinedColumn críptico en la primera
# consulta. Con `expected_heads`, ese estado aborta el arranque nombrando el
# comando exacto que falta.


def _engine_con_esquema_y_revision(revision: str | None) -> Engine:
    engine = _sqlite_engine()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE executions (execution_id TEXT)"))
        if revision is not None:
            conn.execute(text("CREATE TABLE alembic_version (version_num TEXT)"))
            conn.execute(text(f"INSERT INTO alembic_version VALUES ('{revision}')"))
    return engine


def test_pasa_cuando_la_revision_coincide() -> None:
    engine = _engine_con_esquema_y_revision("rev-actual")

    verify_database_ready(
        engine, frozenset({"executions"}), expected_heads=frozenset({"rev-actual"})
    )


def test_falla_cuando_hay_migraciones_sin_aplicar() -> None:
    engine = _engine_con_esquema_y_revision("rev-vieja")

    with pytest.raises(DatabaseNotReadyError) as exc:
        verify_database_ready(
            engine, frozenset({"executions"}), expected_heads=frozenset({"rev-nueva"})
        )

    mensaje = str(exc.value)
    assert "alembic upgrade head" in mensaje
    assert "rev-vieja" in mensaje
    assert "rev-nueva" in mensaje


def test_falla_cuando_no_hay_tabla_de_revision() -> None:
    """Un esquema creado sin Alembic (p. ej. `create_all`) no acredita revisión."""
    engine = _engine_con_esquema_y_revision(None)

    with pytest.raises(DatabaseNotReadyError) as exc:
        verify_database_ready(
            engine, frozenset({"executions"}), expected_heads=frozenset({"rev-nueva"})
        )

    assert "ninguna" in str(exc.value)


def test_sin_expected_heads_no_se_comprueba_revision() -> None:
    """Compatibilidad: sin cabezas declaradas, el chequeo es el de siempre."""
    engine = _engine_con_esquema_y_revision(None)

    verify_database_ready(engine, frozenset({"executions"}))


def test_local_migration_heads_lee_el_checkout_real() -> None:
    from pathlib import Path

    from app.infrastructure.db.readiness import local_migration_heads

    heads = local_migration_heads(Path(__file__).resolve().parents[1] / "alembic")
    assert len(heads) == 1  # una sola línea de migraciones, sin ramas
