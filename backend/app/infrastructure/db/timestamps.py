"""Normalización de fechas leídas de la base de datos.

Postgres `timestamptz` devuelve siempre datetimes con zona horaria. Si por
cualquier razón (un backend futuro, un dato migrado a mano) llegara uno naïve,
se asume UTC: la fábrica solo guarda instantes en UTC. Compartido por los
adaptadores Postgres para no repetir la misma coerción cinco veces.
"""

from __future__ import annotations

from datetime import UTC, datetime


def aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def aware_or_none(value: datetime | None) -> datetime | None:
    return aware(value) if value is not None else None
