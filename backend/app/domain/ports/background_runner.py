"""Puerto de ejecución en segundo plano.

Separa "lanzar un agente" de "esperar a que termine" (fase 1 del sistema de
ejecuciones en segundo plano). El dominio solo describe que un trabajo sin
argumentos se somete y corre en algún momento, fuera de la petición HTTP que lo
pidió: no sabe si detrás hay un hilo, un proceso o una cola. Eso vive en
`infrastructure/process/`.

Deliberadamente no hay forma de cancelar ni de esperar un resultado por este
puerto: el resultado se consulta después, por los registros existentes
(`AgentRunRegistry`, `DeliveryRegistry`), que son la fuente de verdad. Este
puerto solo decide *cuándo* corre el trabajo, nunca qué hace ni qué guarda.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable


class BackgroundRunner(ABC):
    @abstractmethod
    def submit(self, job: Callable[[], None]) -> None:
        """Programa `job` para que corra fuera de la petición actual.

        No devuelve nada y no propaga excepciones de `job`: un trabajo en
        segundo plano que fallara sin control se perdería sin dejar rastro, así
        que quien implemente este puerto debe registrar cualquier excepción que
        `job` deje escapar, nunca dejarla silenciosa ni tirar el proceso.
        """
