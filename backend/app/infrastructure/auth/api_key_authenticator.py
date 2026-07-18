"""Autenticación por API key en cabecera.

La comparación usa `hmac.compare_digest` (biblioteca estándar) y **recorre
siempre todas las entradas configuradas**, sin salir en cuanto encuentra una
coincidencia. Salir antes filtraría por tiempo la posición de la clave dentro de
la lista y, con ello, cuántas claves hay configuradas.
"""

from __future__ import annotations

import hmac
from collections.abc import Sequence

from app.core.config import ApiKeyEntry
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.ports.authenticator import Authenticator


class ApiKeyAuthenticator(Authenticator):
    def __init__(self, entries: Sequence[ApiKeyEntry]) -> None:
        self._entries = tuple(entries)

    def authenticate(self, credential: str | None) -> AuthenticatedPrincipal | None:
        if credential is None:
            return None

        provided = credential.encode("utf-8")
        matched: AuthenticatedPrincipal | None = None

        for entry in self._entries:
            expected = entry.key.get_secret_value().encode("utf-8")
            # Sin `break`: el bucle recorre la lista entera siempre.
            if hmac.compare_digest(provided, expected):
                matched = AuthenticatedPrincipal(
                    principal_id=entry.principal_id,
                    role=entry.role,
                )

        return matched
