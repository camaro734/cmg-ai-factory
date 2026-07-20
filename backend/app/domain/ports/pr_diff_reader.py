"""Puerto de lectura del diff de un Pull Request. SOLO LECTURA, SIN RED.

Separado de `WorkspaceGit` y de `WorkspaceChangeInspector` a propósito, por el
mismo motivo que los separa entre sí (ver `workspace_change_inspector.py`,
ADR 0007, ADR 0010): cada adaptador de lectura tiene su propia lista blanca de
subcomandos git, y ampliar uno existente para que también calcule un diff le
daría una capacidad nueva sin que se notara al leerlo.

Responde a una única pregunta —**qué cambió entre la rama base y la rama
entregada**— para construir la entrada de la revisión automática de Pull
Requests (`domain/entities/pr_review.py`). No escribe nada: ni `add`, ni
`commit`, ni el índice.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class PullRequestDiff:
    changed_files: tuple[str, ...]
    diff: str


class PullRequestDiffReader(ABC):
    @abstractmethod
    def diff(
        self, *, workspace_path: Path, base_branch: str, branch: str
    ) -> PullRequestDiff | None:
        """Diff entre `base_branch` y `branch`. None si no se pudo calcular.

        No saber es un dato legítimo, no un error: quien llama lo convierte en
        un aviso, no en el fracaso de la entrega ya completada.
        """
