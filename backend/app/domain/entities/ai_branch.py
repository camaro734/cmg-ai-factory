"""Nombre de rama de agente.

Invariante de `AGENTS.md`: los agentes solo trabajan en ramas `ai/*`. Aquí vive
la regla completa —prefijo y forma— porque una rama llega desde HTTP y acaba
siendo un argumento de `git worktree add` y un nombre de directorio.

La validación de forma no es cosmética: `refs/heads/<rama>` acaba en disco, y
nombres con `..`, `//`, espacios o terminados en `.lock` o bien los rechaza Git
o bien producen rutas ambiguas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.exceptions import DomainValidationError

AI_BRANCH_PREFIX = "ai/"

# Minúsculas, dígitos, punto, guion y barra. Debe empezar por 'ai/' y cada
# segmento debe empezar por carácter alfanumérico.
BRANCH_PATTERN = re.compile(r"^ai/[a-z0-9][a-z0-9._\-]*(/[a-z0-9][a-z0-9._\-]*)*$")

MAX_BRANCH_LENGTH = 120


@dataclass(frozen=True, slots=True)
class AiBranch:
    """Rama de trabajo de un agente. Siempre `ai/...`."""

    value: str

    def __post_init__(self) -> None:
        if not self.value.startswith(AI_BRANCH_PREFIX):
            raise DomainValidationError(
                f"La rama '{self.value}' debe empezar por '{AI_BRANCH_PREFIX}'."
            )

        if len(self.value) > MAX_BRANCH_LENGTH:
            raise DomainValidationError(
                f"El nombre de rama supera los {MAX_BRANCH_LENGTH} caracteres."
            )

        if not BRANCH_PATTERN.match(self.value):
            raise DomainValidationError(
                f"La rama '{self.value}' no tiene un nombre válido: se admiten "
                "minúsculas, dígitos, '.', '-' y '/' como separador."
            )

        # Git rechaza estos casos, pero se comprueban aquí para que el error sea
        # nuestro y no un stderr de git.
        if ".." in self.value or self.value.endswith((".lock", "/", ".")):
            raise DomainValidationError(f"La rama '{self.value}' tiene un nombre ambiguo.")

    def __str__(self) -> str:
        return self.value
