"""Entorno de Alembic (ADR 0012).

La URL de la base de datos se lee de `AFA_DATABASE_URL` a través de `Settings`,
no del `alembic.ini`: así la contraseña nunca cae en un fichero versionado y la
misma URL vale para la aplicación y para las migraciones. Sin la variable
declarada, `alembic` falla con un mensaje claro en vez de conectarse a ningún
sitio por defecto.

`target_metadata` es el `MetaData` de los modelos ORM, para que
`alembic revision --autogenerate` compare el esquema real contra ellos.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from app.core.config import load_settings

# `models` se importa por su efecto secundario: registra todas las tablas en
# `Base.metadata`, que es lo que Alembic compara al autogenerar. El orden entre
# imports es indiferente (todos se resuelven al cargar el módulo).
from app.infrastructure.db import models  # noqa: F401
from app.infrastructure.db.base import Base
from app.infrastructure.db.engine import create_db_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    settings = load_settings()
    if settings.database_url is None:
        raise RuntimeError(
            "AFA_DATABASE_URL no está declarada: Alembic necesita la URL de "
            "PostgreSQL para migrar. Declárala en el entorno antes de ejecutar "
            "`alembic upgrade head`."
        )
    return settings.database_url.get_secret_value()


def run_migrations_offline() -> None:
    """Migraciones en modo 'offline': emite SQL sin abrir conexión."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Migraciones en modo 'online': abre conexión y aplica dentro de una
    transacción."""
    engine = create_db_engine(_database_url())
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
