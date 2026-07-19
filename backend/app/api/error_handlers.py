"""Traducción de excepciones a respuestas HTTP.

Regla: hacia fuera solo salen mensajes de negocio que nosotros hemos escrito.
Nunca stack traces, rutas de ficheros, nombres de host ni valores de
configuración. Lo que no está controlado se convierte en un 500 genérico y el
detalle se queda en el log del servidor.
"""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.core.exceptions import AIFactoryError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    DomainValidationError,
)

logger = get_logger(__name__)

GENERIC_ERROR_MESSAGE = "Error interno del servidor."


async def domain_validation_handler(request: Request, exc: Exception) -> JSONResponse:
    """422: la petición es sintácticamente válida pero viola una regla de negocio.

    El mensaje procede de nuestras propias invariantes, así que es seguro
    mostrarlo: describe la regla, no el estado interno.
    """
    logger.info("violacion_de_invariante", path=request.url.path, error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": str(exc)},
    )


async def authentication_handler(request: Request, exc: Exception) -> JSONResponse:
    """401. El mensaje es idéntico falte la clave o sea desconocida."""
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"detail": str(exc)},
    )


async def authorization_handler(request: Request, exc: Exception) -> JSONResponse:
    """403. No se indica qué permiso falta ni cuál haría falta."""
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": str(exc)},
    )


async def not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.info("recurso_no_encontrado", path=request.url.path, error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": str(exc)},
    )


async def conflict_handler(request: Request, exc: Exception) -> JSONResponse:
    """409: el estado actual impide la operación.

    El mensaje es siempre uno de los nuestros. El detalle de por qué falló git
    —incluido su stderr, que puede contener rutas— se queda en el log.
    """
    logger.info("conflicto_de_estado", path=request.url.path, error=str(exc))
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": str(exc)},
    )


async def ai_factory_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """500 genérico para el resto de errores de la plataforma.

    Estos mensajes SÍ pueden contener detalles internos (rutas de configuración,
    nombres de adaptadores), así que no se exponen.
    """
    logger.error("error_de_plataforma", path=request.url.path, error=str(exc), exc_info=exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": GENERIC_ERROR_MESSAGE},
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """500 genérico para lo que no habíamos previsto."""
    logger.error("error_no_controlado", path=request.url.path, exc_info=exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": GENERIC_ERROR_MESSAGE},
    )


def register_error_handlers(app: FastAPI) -> None:
    """Registra los manejadores de más específico a más general."""
    app.add_exception_handler(AuthenticationError, authentication_handler)
    app.add_exception_handler(AuthorizationError, authorization_handler)
    app.add_exception_handler(DomainValidationError, domain_validation_handler)
    app.add_exception_handler(NotFoundError, not_found_handler)
    app.add_exception_handler(ConflictError, conflict_handler)
    app.add_exception_handler(AIFactoryError, ai_factory_error_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
