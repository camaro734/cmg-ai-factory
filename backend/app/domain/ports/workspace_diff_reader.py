"""Puerto de lectura del diff de trabajo de un workspace. SOLO LECTURA, SIN RED.

Responde a una única pregunta —**qué dejó el developer sin confirmar en el
workspace**— para que el agente de seguridad y el revisor puedan mirar el cambio
real antes de que exista ningún commit (ADR 0014). El developer deja el workspace
sucio a propósito (ADR 0010): no hay commit todavía, así que el diff que importa
es el del árbol de trabajo, no el de una rama contra otra.

Separado de `WorkspaceGit`, `WorkspaceChangeInspector` y `PullRequestDiffReader`
por el mismo motivo que los separa entre sí (ADR 0007, ADR 0010): cada adaptador
de lectura tiene su propia lista blanca de subcomandos git, y ampliar uno
existente para que también devolviera el texto del diff le daría una capacidad
nueva sin que se notara al leerlo. **No escribe nada**: ni `add`, ni `commit`, ni
el índice del workspace.

Limitación asumida, heredada del ADR 0010: `git diff` del árbol de trabajo no
muestra el **contenido** de los ficheros sin seguimiento (mostrarlo exigiría un
`git add`, que escribe en el índice y está prohibido). Los ficheros nuevos se
listan por su ruta, pero su contenido no viaja en el diff. Es preferible a
escribir en el índice del workspace.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class WorkspaceDiff:
    """El diff del árbol de trabajo. `changed_files` son rutas relativas."""

    diff: str
    changed_files: tuple[str, ...]


class WorkspaceDiffReader(ABC):
    @abstractmethod
    def diff(self, workspace_path: Path) -> WorkspaceDiff | None:
        """Diff sin confirmar del workspace. None si no se pudo calcular.

        No saber es un dato legítimo, no un error: quien llama decide qué hacer
        (seguridad debe tratar la ausencia de diff con cautela, no como visto
        bueno).
        """
