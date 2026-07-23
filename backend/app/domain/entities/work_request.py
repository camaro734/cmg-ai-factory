"""Entidad WorkRequest: la petición en bruto de una persona."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.entities.project_key import ProjectKey
from app.domain.exceptions import DomainValidationError


@dataclass(frozen=True, slots=True)
class WorkRequest:
    id: str
    description: str
    project_hint: ProjectKey | None = None
    # Preferencia del usuario sobre si la tarea es visual (ADR 0019). `None` deja
    # decidir a la heurística de `planning_rules`; `True`/`False` la fuerza. Es una
    # preferencia, no un dato de confianza: el valor autoritativo lo calcula
    # siempre el servidor al planificar.
    visual_override: bool | None = None
    # Preferencia del usuario sobre si la tarea lleva investigación previa
    # (toggle "Investigar antes", ADR 0020). Mismo contrato que `visual_override`:
    # `None` deja decidir a la heurística; el servidor calcula el valor autoritativo.
    research_override: bool | None = None

    def __post_init__(self) -> None:
        if not self.id:
            raise DomainValidationError("La petición necesita un identificador.")
        if not self.description.strip():
            raise DomainValidationError("La petición necesita una descripción.")
