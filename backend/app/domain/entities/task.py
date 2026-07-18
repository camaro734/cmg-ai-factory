"""Entidad Task: una unidad de trabajo encargada a un agente.

Estructura únicamente. No hay ejecución ni persistencia.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.exceptions import DomainValidationError


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    project_key: str
    agent_name: str
    description: str
    branch: str
    status: TaskStatus = TaskStatus.PENDING

    def __post_init__(self) -> None:
        if not self.branch.startswith("ai/"):
            # Invariante: los agentes solo trabajan en ramas ai/* (ver AGENTS.md).
            raise DomainValidationError(f"La rama '{self.branch}' debe empezar por 'ai/'.")
