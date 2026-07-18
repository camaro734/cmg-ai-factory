"""Puerto de autenticación.

Recibe una credencial en texto, no un objeto de FastAPI: el dominio no sabe que
existe HTTP ni de qué cabecera salió la credencial.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.authenticated_principal import AuthenticatedPrincipal


class Authenticator(ABC):
    @abstractmethod
    def authenticate(self, credential: str | None) -> AuthenticatedPrincipal | None:
        """Devuelve el principal, o None si la credencial falta o no es válida.

        No debe distinguir entre 'falta' e 'inválida': quien llama traduce ambos
        casos a la misma respuesta.
        """
