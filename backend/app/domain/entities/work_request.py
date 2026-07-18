"""Entidad WorkRequest: la petición en bruto de una persona."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.entities.execution_plan import ProjectKey
from app.domain.exceptions import DomainValidationError


@dataclass(frozen=True, slots=True)
class WorkRequest:
    id: str
    description: str
    project_hint: ProjectKey | None = None

    def __post_init__(self) -> None:
        if not self.id:
            raise DomainValidationError("La petición necesita un identificador.")
        if not self.description.strip():
            raise DomainValidationError("La petición necesita una descripción.")
