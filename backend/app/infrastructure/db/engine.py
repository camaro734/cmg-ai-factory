"""Motor y fábrica de sesiones de SQLAlchemy (síncronos).

**Por qué síncrono y no asyncio** (ADR 0012): los cinco puertos de registro del
dominio son síncronos (`def save`, `def get`, `def list_all`). Un motor asíncrono
obligaría a un puente sync↔async en cada método, y ese puente se bloquearía —o
peor, deadlockearía— cuando lo invoca un endpoint ya asíncrono (`ai_providers`).
Un motor síncrono mantiene los puertos intactos y sin puentes. FastAPI ejecuta
los endpoints síncronos en su threadpool; la I/O contra un Postgres local es de
microsegundos.

Construir el motor NO abre ninguna conexión: `create_engine` es perezoso y la
primera conexión se abre al primer uso. Igual que los adaptadores JSON, que no
tocan el disco hasta el primer guardado.
"""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

# Prefijo canónico del driver. Aceptamos `postgresql://` y `postgres://` (el que
# emiten algunos gestores) y los normalizamos al driver psycopg 3.
_PSYCOPG_DRIVER = "postgresql+psycopg://"


def normalize_database_url(url: str) -> str:
    """Fuerza el driver psycopg 3 sobre una URL de Postgres.

    `postgresql://` a secas dejaría que SQLAlchemy eligiera el driver por
    defecto (psycopg2, que no está instalado). Se reescribe el esquema para no
    depender de que quien configure la URL conozca el sufijo `+psycopg`.
    """
    for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return _PSYCOPG_DRIVER + url[len(prefix) :]
    return url


def create_db_engine(url: str) -> Engine:
    """Crea el motor. No abre conexión hasta el primer uso.

    - `pool_pre_ping`: descarta conexiones muertas (reinicio de Postgres, corte
      de red) en vez de fallar la primera petición que las reutilice.
    - `future`: API 2.0 estricta.
    """
    return create_engine(
        normalize_database_url(url),
        pool_pre_ping=True,
        future=True,
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Fábrica de sesiones. `expire_on_commit=False` para poder leer los atributos
    de un objeto después de confirmar la transacción sin un SELECT extra."""
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
