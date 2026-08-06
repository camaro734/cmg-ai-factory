"""Lector local de documentación de un proyecto, de solo lectura (ADR 0020).

Lee unos pocos ficheros de documentación del repositorio del proyecto (README y
`docs/*.md`), acotados en número y tamaño, y los devuelve como un único texto
apto para el prompt del Investigador. No sigue enlaces simbólicos fuera del
repositorio, no lista nada más y no escribe nunca.

El texto resultante lleva los nombres RELATIVOS de los ficheros, jamás rutas
absolutas de la máquina (mismo criterio que el resto de la plataforma).
"""

from __future__ import annotations

from pathlib import Path

from app.core.logging import get_logger
from app.domain.ports.project_docs_reader import ProjectDocsReader

logger = get_logger(__name__)

#: Cuántos ficheros de documentación se leen como mucho.
MAX_DOC_FILES = 4

#: Tope de caracteres que se conservan de cada fichero.
MAX_CHARS_PER_FILE = 3_000


class LocalProjectDocsReader(ProjectDocsReader):
    def read(self, project_local_path: Path) -> str | None:
        candidatos = self._candidates(project_local_path)
        bloques: list[str] = []
        for ruta in candidatos[:MAX_DOC_FILES]:
            try:
                texto = ruta.read_text(encoding="utf-8", errors="replace")
            except OSError:
                logger.warning("doc_de_proyecto_ilegible", file=ruta.name)
                continue
            if not texto.strip():
                continue
            relativo = ruta.relative_to(project_local_path).as_posix()
            bloques.append(f"--- {relativo} ---\n{texto.strip()[:MAX_CHARS_PER_FILE]}")
        return "\n\n".join(bloques) or None

    @staticmethod
    def _candidates(root: Path) -> list[Path]:
        """README primero, después la documentación de `docs/`, en orden estable.

        Solo ficheros reales dentro del repositorio: un enlace simbólico que
        apunte fuera se descarta.
        """
        rutas = [root / "README.md", *sorted((root / "docs").glob("*.md"))]
        seguros: list[Path] = []
        for ruta in rutas:
            try:
                if not ruta.is_file():
                    continue
                if not ruta.resolve().is_relative_to(root.resolve()):
                    continue
            except OSError:
                continue
            seguros.append(ruta)
        return seguros
