"""Entidad AuthenticatedPrincipal: quién está haciendo la petición.

No contiene la credencial. Una vez autenticada la petición, la clave deja de
existir para el resto del sistema: así no puede acabar en un log, en un informe
ni en una respuesta por descuido.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.entities.role import ROLE_PERMISSIONS, Permission, Role
from app.domain.exceptions import DomainValidationError

ANONYMOUS_PRINCIPAL_ID = "anonymous"


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    principal_id: str
    role: Role

    def __post_init__(self) -> None:
        if not self.principal_id.strip():
            raise DomainValidationError("El principal necesita un identificador.")

    def has(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]
