"""Puerto de almacenamiento de informes del revisor (ADR 0014).

El revisor produce un informe en markdown que, según el flujo obligatorio de
`AGENTS.md`, acaba en `reports/`. Este puerto guarda ese artefacto y devuelve su
**ruta relativa** (el nombre del fichero dentro del directorio de informes),
nunca una ruta absoluta: quien lo persiste en el registro del pipeline no debe
poder filtrar dónde vive el directorio en la máquina.

El markdown llega ya **redactado** por el revisor (`output_safety`, ADR 0013):
este puerto solo lo escribe, no lo interpreta ni lo vuelve a limpiar.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class ReportStore(ABC):
    @abstractmethod
    def save_report(self, *, execution_id: str, markdown: str) -> str:
        """Guarda el informe de una ejecución y devuelve su ruta relativa.

        `execution_id` es un identificador seguro por construcción (patrón
        `exec--…`), así que da nombre a un fichero sin poder expresar una
        travesía de rutas. Si ya existía un informe para esa ejecución, se
        reemplaza: el pipeline es único por ejecución.
        """
