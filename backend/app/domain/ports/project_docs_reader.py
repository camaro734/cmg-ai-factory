"""Puerto de lectura de documentación interna de un proyecto (ADR 0020).

El Investigador puede usar la documentación del propio proyecto como contexto
interno, pero un agente de rol no lee ficheros (guard estructural, ADR 0013):
quien lee es este puerto, invocado por el **pipeline**, y el texto resultante
viaja al agente como dato de su contexto, delimitado como el resto.

Solo lectura, acotado y sin rutas en el resultado: el adaptador devuelve texto
plano listo para un prompt, nunca rutas absolutas de la máquina.

Este puerto es **nuevo**: no toca ninguno de los puertos existentes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class ProjectDocsReader(ABC):
    """Contrato mínimo: un resumen textual de la documentación del proyecto."""

    @abstractmethod
    def read(self, project_local_path: Path) -> str | None:
        """Texto acotado con la documentación relevante, o `None` si no hay.

        Puede lanzar `OSError` si el repositorio no es legible; quien invoca lo
        tolera y continúa sin documentación interna.
        """
