"""Puerto del progreso EN CURSO de una entrega.

La Entrega es síncrona (ADR 0011): mientras corre, no hay ningún registro
persistido que diga en qué fase está. Este puerto existe solo para que quien
consulte el estado de una ejecución en segundo plano pueda ver "verificando" o
"publicando rama" mientras la entrega todavía no ha terminado, no para
persistir nada — es efímero por construcción y se pierde si el proceso se
reinicia, exactamente igual que "la entrega está en curso" ya se perdía antes.
La fuente de verdad sigue siendo `DeliveryRegistry` una vez la entrega acaba.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.domain.entities.delivery import DeliveryPhaseName


class DeliveryProgress(ABC):
    @abstractmethod
    def set_phase(self, execution_id: str, phase: DeliveryPhaseName) -> None:
        """Registra que la entrega de `execution_id` ha empezado esta fase."""

    @abstractmethod
    def clear(self, execution_id: str) -> None:
        """Olvida el progreso en curso: la entrega de `execution_id` ya terminó."""

    @abstractmethod
    def get(self, execution_id: str) -> DeliveryPhaseName | None:
        """La fase en curso de `execution_id`, o None si no hay ninguna entrega corriendo."""
