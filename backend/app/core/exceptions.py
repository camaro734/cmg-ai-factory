"""Excepciones de aplicación e infraestructura.

La raíz de la jerarquía (`AIFactoryError`) se define en el dominio y se
reexporta aquí por comodidad de las capas exteriores.
"""

from __future__ import annotations

from app.domain.exceptions import AIFactoryError, DomainValidationError

__all__ = [
    "AIFactoryError",
    "ConfigurationError",
    "ConflictError",
    "DomainValidationError",
    "NotFoundError",
    "NotImplementedAdapterError",
]


class ConfigurationError(AIFactoryError):
    """La configuración es inválida o está incompleta."""


class ConflictError(AIFactoryError):
    """La operación choca con el estado actual del sistema.

    El caso típico del Workspace Manager: la rama ya existe, la ruta está
    ocupada o el árbol de trabajo tiene cambios. No es un fallo del servidor ni
    un error de forma de la petición: es un "ahora mismo no se puede".

    El mensaje lo escribimos nosotros y se muestra al cliente, así que no debe
    contener rutas absolutas ni stderr de git.
    """


class NotFoundError(AIFactoryError):
    """No existe el recurso solicitado."""


class NotImplementedAdapterError(AIFactoryError):
    """El adaptador existe como stub pero todavía no tiene implementación real."""
