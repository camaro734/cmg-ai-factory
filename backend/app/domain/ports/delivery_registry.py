"""Puerto del registro de entregas.

Sin base de datos (ADR 0003): un fichero JSON por ejecución. A diferencia de los
registros de comandos y de agente, aquí no hace falta distinguir `save_new` de
`update`: una ejecución tiene como mucho una entrega vigente, y reintentar una
entrega que falló **debe** poder sobrescribir el resultado anterior — es
exactamente lo que pide un reintento manual. Lo único que hay que preservar es
que la entrega en curso, si la hay, no se pisa a sí misma: eso lo arbitra el
mismo `CommandLock` que ya usa `PublishExecution`, no este puerto.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.delivery import Delivery


class DeliveryRegistry(ABC):
    @abstractmethod
    def save(self, delivery: Delivery) -> None:
        """Guarda la última entrega conocida de `delivery.execution_id`.

        Sobrescribe cualquier entrega anterior de la misma ejecución: es lo que
        hace posible un reintento manual sin perder la ejecución de agente que
        lo originó (esa vive en `AgentRunRegistry`, sin relación con esto).
        """

    @abstractmethod
    def get(self, execution_id: str) -> Delivery | None:
        """La última entrega conocida de una ejecución, o None si no hay ninguna."""
