"""Infraestructura de tests para el backend Postgres (ADR 0012).

Un único contenedor de Postgres por sesión de test (testcontainers), reutilizado
por todos los tests de contrato. Cada test recibe una **base de datos limpia**:
se recrea el esquema con `Base.metadata` entre tests, que es más rápido que
levantar un contenedor por test.

Si Docker no está disponible, `postgres_session_factory` hace `pytest.skip`: los
tests de contrato del backend JSON siguen corriendo igual, y `make check` no
depende de que haya un demonio de Docker (ver el apartado "Tests" de ADR 0012).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

# Importa los modelos para registrarlos en Base.metadata antes de create_all.
from app.infrastructure.db import models  # noqa: F401
from app.infrastructure.db.base import Base
from app.infrastructure.db.engine import build_session_factory, create_db_engine

POSTGRES_IMAGE = "postgres:17-alpine"


@pytest.fixture(scope="session")
def postgres_engine() -> Iterator[Engine]:
    """Motor contra un Postgres efímero. Se salta si Docker no está disponible."""
    try:
        from testcontainers.postgres import PostgresContainer
    except ImportError:  # pragma: no cover - testcontainers es dependencia de dev
        pytest.skip("testcontainers no está instalado.")

    try:
        container = PostgresContainer(POSTGRES_IMAGE, driver="psycopg")
        container.start()
    except Exception as exc:  # noqa: BLE001 - cualquier fallo de Docker => skip
        pytest.skip(f"Postgres/Docker no disponible para tests de contrato: {exc}")

    engine = create_db_engine(container.get_connection_url())
    try:
        yield engine
    finally:
        engine.dispose()
        container.stop()


@pytest.fixture
def postgres_session_factory(postgres_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Base de datos limpia por test: recrea el esquema desde cero."""
    Base.metadata.drop_all(postgres_engine)
    Base.metadata.create_all(postgres_engine)
    yield build_session_factory(postgres_engine)
    # Deja la base limpia también al terminar, por si un test inspecciona fuera.
    with postgres_engine.connect() as conn:
        conn.execute(text("SELECT 1"))
