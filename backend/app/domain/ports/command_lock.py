"""Puerto del bloqueo exclusivo por ejecución.

Dos comandos a la vez sobre el mismo workspace se pisan: `.pytest_cache`,
`node_modules/.cache` y `.next` son estado compartido, y dos procesos
escribiéndolo producen resultados que no significan nada. La ejecución paralela
está fuera de alcance en v1 (ADR 0009), así que se impide, no se coordina.

El bloqueo se toma por `execution_id`, que es 1:1 con el workspace.

Es un gestor de contexto a propósito: el `finally` de liberar no debe depender
de que cada llamante se acuerde de escribirlo. Se libera al salir, también si el
comando falla, si vence el plazo o si salta una excepción.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import AbstractContextManager


class LockNotAvailableError(Exception):
    """Ya hay un comando en curso para esa ejecución."""


class CommandLock(ABC):
    @abstractmethod
    def hold(self, key: str) -> AbstractContextManager[None]:
        """Toma el bloqueo en exclusiva mientras dure el bloque.

        La adquisición debe ser **atómica**: dos llamadas simultáneas con la
        misma clave no pueden tener éxito las dos. Si ya está tomado, lanza
        `LockNotAvailableError` y **no** sobrescribe el bloqueo existente.
        """
