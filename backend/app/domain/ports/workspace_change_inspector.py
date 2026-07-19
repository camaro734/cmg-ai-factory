"""Puerto de inspección de cambios en un workspace. SOLO LECTURA.

Responde a una única pregunta —**¿qué tocó el agente?**— y la responde sin
escribir nada: ni `git add`, ni `git commit`, ni el índice, ni un fichero.

Está separado de `WorkspaceGit` a propósito. Aquel **escribe** (crea ramas y
worktrees) y tiene una lista blanca que un test fija exactamente en
`{worktree, rev-parse, status, branch}`. Medir cambios necesita `git diff`, y
añadirlo allí daría capacidad nueva a un adaptador de escritura sin que se notara
al leerlo. Es el mismo razonamiento con el que el ADR 0007 decidió no ampliar el
`LocalRepositoryInspector`, aplicado otra vez (ADR 0010).

Devuelve `WorkspaceChanges`, cuyas rutas son **relativas al workspace** por
invariante: este puerto no puede filtrar la ruta de la máquina ni queriendo.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.domain.entities.agent_run import WorkspaceChanges


class WorkspaceChangeInspector(ABC):
    @abstractmethod
    def changes_in(self, workspace_path: Path) -> WorkspaceChanges | None:
        """Resumen de los cambios del workspace. None si no se pudo determinar.

        No saber es un dato legítimo, no un error: si git falla, la ejecución de
        agente se registra igual y el resumen queda vacío con un aviso, en lugar
        de perder el resultado entero por no poder contar líneas.
        """
