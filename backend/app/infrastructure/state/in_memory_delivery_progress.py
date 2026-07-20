"""Progreso de entrega en memoria, protegido por un `Lock`.

Un simple diccionario bastaría para un único hilo, pero la entrega en segundo
plano corre en un hilo del `ThreadBackgroundRunner` mientras la petición HTTP
que consulta el progreso corre en otro: sin bloqueo, una lectura a mitad de
escritura podría ver un estado a medias en máquinas donde el GIL no basta como
garantía (no es el caso de CPython para un `dict.__setitem__`, pero explicitar
el bloqueo evita tener que razonar sobre esa garantía de implementación).
"""

from __future__ import annotations

import threading

from app.domain.entities.delivery import DeliveryPhaseName
from app.domain.ports.delivery_progress import DeliveryProgress


class InMemoryDeliveryProgress(DeliveryProgress):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._phases: dict[str, DeliveryPhaseName] = {}

    def set_phase(self, execution_id: str, phase: DeliveryPhaseName) -> None:
        with self._lock:
            self._phases[execution_id] = phase

    def clear(self, execution_id: str) -> None:
        with self._lock:
            self._phases.pop(execution_id, None)

    def get(self, execution_id: str) -> DeliveryPhaseName | None:
        with self._lock:
            return self._phases.get(execution_id)
