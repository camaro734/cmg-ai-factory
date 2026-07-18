"""Excepciones del dominio.

La raíz de la jerarquía vive aquí, en la capa más interna, para que el dominio
siga sin depender de nada externo. Las capas exteriores la importan hacia
dentro, que es la dirección permitida.
"""

from __future__ import annotations


class AIFactoryError(Exception):
    """Error base de la plataforma."""


class DomainValidationError(AIFactoryError, ValueError):
    """Se ha violado una invariante del dominio.

    Deriva también de ValueError para que el código que ya captura errores de
    valor —por ejemplo al parsear configuración— siga funcionando igual.
    """
