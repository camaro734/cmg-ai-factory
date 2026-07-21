"""Base declarativa y convención de nombres de SQLAlchemy.

Una convención de nombres explícita para índices y restricciones: sin ella,
Alembic genera nombres autogenerados que dificultan escribir migraciones de
`downgrade` deterministas. Con ella, cada constraint tiene un nombre estable y
reproducible.
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Base de todos los modelos ORM de la fábrica.

    El `schema` no se fija aquí: se usa el `search_path` por defecto (public) de
    la conexión, que es lo que provisiona el compose. Todas las tablas viven en
    el mismo esquema.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
