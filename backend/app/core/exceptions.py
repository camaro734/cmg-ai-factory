"""Excepciones del dominio y de la aplicación.

No dependen de FastAPI: la capa de API es quien las traduce a respuestas HTTP.
"""

from __future__ import annotations


class AIFactoryError(Exception):
    """Error base de la plataforma."""


class ConfigurationError(AIFactoryError):
    """La configuración es inválida o está incompleta."""


class NotFoundError(AIFactoryError):
    """No existe el recurso solicitado."""


class NotImplementedAdapterError(AIFactoryError):
    """El adaptador existe como stub pero todavía no tiene implementación real."""
