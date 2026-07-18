"""Excepciones de aplicación e infraestructura.

La raíz de la jerarquía (`AIFactoryError`) se define en el dominio y se
reexporta aquí por comodidad de las capas exteriores.
"""

from __future__ import annotations

from app.domain.exceptions import AIFactoryError, DomainValidationError

__all__ = [
    "AIFactoryError",
    "ConfigurationError",
    "DomainValidationError",
    "NotFoundError",
    "NotImplementedAdapterError",
]


class ConfigurationError(AIFactoryError):
    """La configuración es inválida o está incompleta."""


class NotFoundError(AIFactoryError):
    """No existe el recurso solicitado."""


class NotImplementedAdapterError(AIFactoryError):
    """El adaptador existe como stub pero todavía no tiene implementación real."""
