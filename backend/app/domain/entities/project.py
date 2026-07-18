"""Entidad Project: un repositorio gestionado por la fábrica de IA."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.domain.exceptions import DomainValidationError


@dataclass(frozen=True, slots=True)
class Project:
    key: str
    repository: Path
    workspaces: Path
    default_branch: str = "main"
    production_access: bool = False

    def __post_init__(self) -> None:
        if not self.key:
            raise DomainValidationError("El proyecto necesita una clave.")
        if self.production_access:
            # Invariante de la política de seguridad: ver docs/SECURITY_POLICY.md
            raise DomainValidationError(
                f"El proyecto '{self.key}' declara acceso a producción, "
                "prohibido por la política de seguridad."
            )
