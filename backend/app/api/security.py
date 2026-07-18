"""Autenticación y autorización en la capa HTTP.

`require_principal` se aplica a nivel de router en `/api/v1`, de modo que todo
endpoint nuevo nace protegido: para dejarlo público hay que sacarlo
explícitamente de ese router, que es una decisión visible en el diff.

Los logs registran principal_id, rol, ruta y resultado. Nunca la credencial, ni
fragmentos, ni hashes: cualquiera de las tres cosas sería reutilizable o
permitiría confirmar una clave por comparación.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, Request

from app.core.logging import get_logger
from app.domain.entities.authenticated_principal import (
    ANONYMOUS_PRINCIPAL_ID,
    AuthenticatedPrincipal,
)
from app.domain.entities.role import Permission
from app.domain.exceptions import AuthenticationError, AuthorizationError
from app.domain.ports.authenticator import Authenticator

logger = get_logger(__name__)

API_KEY_HEADER = "X-API-Key"


def get_authenticator(request: Request) -> Authenticator:
    return request.app.state.authenticator  # type: ignore[no-any-return]


def require_principal(
    request: Request,
    authenticator: Annotated[Authenticator, Depends(get_authenticator)],
    api_key: Annotated[str | None, Header(alias=API_KEY_HEADER)] = None,
) -> AuthenticatedPrincipal:
    principal = authenticator.authenticate(api_key)

    if principal is None:
        logger.info(
            "acceso",
            principal_id=ANONYMOUS_PRINCIPAL_ID,
            role=None,
            path=request.url.path,
            outcome="denied",
            reason="unauthenticated",
        )
        # Mismo error para credencial ausente y credencial desconocida.
        raise AuthenticationError("Credenciales requeridas.")

    return principal


def require_permission(
    permission: Permission,
) -> Callable[[Request, AuthenticatedPrincipal], AuthenticatedPrincipal]:
    """Construye una dependencia que exige un permiso concreto."""

    def dependency(
        request: Request,
        principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    ) -> AuthenticatedPrincipal:
        allowed = principal.has(permission)
        logger.info(
            "acceso",
            principal_id=principal.principal_id,
            role=principal.role.value,
            path=request.url.path,
            permission=permission.value,
            outcome="allowed" if allowed else "denied",
        )
        if not allowed:
            raise AuthorizationError("Permisos insuficientes.")
        return principal

    return dependency
